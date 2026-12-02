"""G7 voice retention worker and audio storage tests.

All tests run on a private in-memory SQLite engine so retention scans never
see rows left by other tests. PostgreSQL-only features (advisory lock, RLS
context, the SECURITY DEFINER tenant function) are exercised through their
SQLite-safe branches or by patching the boundary helpers.
"""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.db import Base
from app.models import (
    Approval,
    AudioArtifactState,
    AuditEvent,
    Conversation,
    DispatchStatus,
    Message,
    ResumeDispatch,
    RetentionRun,
    RetentionRunStatus,
    RetentionRunTenant,
    Tenant,
    User,
    VoiceAudioArtifact,
    VoiceSession,
    VoiceSessionStatus,
)
from app.models.approval import ApprovalStatus
from app.services import retention as retention_module
from app.services.retention import run_retention
from app.voice.audio_store import artifact_path, store_audio_frame

NOW = datetime(2026, 1, 31, 12, 0, tzinfo=UTC)
DAYS = 30
OLD = NOW - timedelta(days=60)
RECENT = NOW - timedelta(days=2)


@pytest_asyncio.fixture
async def retention_factory():
    """A private in-memory engine with a fresh schema for each test."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_fk(dbapi_conn, _record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _seed_base(factory) -> tuple[uuid.UUID, uuid.UUID]:
    async with factory() as session:
        tenant = Tenant(
            name="Retention Tenant",
            domain=f"ret-{uuid.uuid4().hex[:8]}@example.com",
            email=f"admin-{uuid.uuid4().hex[:8]}@example.com",
            is_active=True,
            settings={},
        )
        session.add(tenant)
        await session.flush()
        user = User(
            email=f"user-{uuid.uuid4().hex[:8]}@example.com",
            full_name="Retention User",
            password_hash="placeholder",
            tenant_id=tenant.id,
            is_active=True,
            is_verified=True,
        )
        session.add(user)
        await session.flush()
        await session.commit()
        return tenant.id, user.id


async def _add_conversation(factory, tenant_id: uuid.UUID) -> uuid.UUID:
    from app.models import Conversation

    async with factory() as session:
        row = Conversation(tenant_id=tenant_id, channel="voice")
        session.add(row)
        await session.flush()
        conv_id = row.id
        await session.commit()
        return conv_id


async def _add_session(
    factory,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    conversation_id: uuid.UUID,
    completed_at: datetime,
) -> uuid.UUID:
    async with factory() as session:
        row = VoiceSession(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            actor_id=actor_id,
            status=VoiceSessionStatus.COMPLETED,
            completed_at=completed_at,
            last_activity_at=completed_at,
            current_turn=0,
        )
        session.add(row)
        await session.flush()
        session_id = row.id
        await session.commit()
        return session_id


async def _add_voice_message(factory, *, conversation_id: uuid.UUID, timestamp: datetime) -> None:
    async with factory() as session:
        session.add(
            Message(
                conversation_id=conversation_id,
                sender_type="user",
                content="old voice transcript",
                channel="voice",
                is_transcribed=True,
                timestamp=timestamp,
            )
        )
        await session.commit()


async def _add_artifact(
    factory,
    *,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID,
    created_at: datetime,
    storage_key: str | None = None,
) -> uuid.UUID:
    async with factory() as session:
        row = VoiceAudioArtifact(
            tenant_id=tenant_id,
            session_id=session_id,
            storage_key=storage_key or f"{tenant_id}/{session_id}.pcm",
            state=AudioArtifactState.READY,
            created_at=created_at,
        )
        session.add(row)
        await session.flush()
        artifact_id = row.id
        await session.commit()
        return artifact_id


@pytest.mark.asyncio
async def test_purges_old_keeps_recent_and_writes_audit(retention_factory):
    tenant_id, actor_id = await _seed_base(retention_factory)
    old_conv = await _add_conversation(retention_factory, tenant_id)
    recent_conv = await _add_conversation(retention_factory, tenant_id)
    old_session = await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=old_conv,
        completed_at=OLD,
    )
    recent_session = await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=recent_conv,
        completed_at=RECENT,
    )
    await _add_voice_message(retention_factory, conversation_id=old_conv, timestamp=OLD)
    await _add_voice_message(retention_factory, conversation_id=old_conv, timestamp=RECENT)
    await _add_artifact(
        retention_factory,
        tenant_id=tenant_id,
        session_id=old_session,
        created_at=OLD,
    )

    report = await run_retention(
        session_factory=retention_factory,
        now=NOW,
        retention_days=DAYS,
        audio_root="/tmp/helix-retention-test",
        acquire_lock=False,
    )

    assert report.status == RetentionRunStatus.COMPLETED
    assert report.sessions_deleted == 1
    assert report.messages_deleted == 1
    assert report.audio_files_deleted == 1
    assert report.failures == 0
    assert report.tenants == 1
    async with retention_factory() as session:
        ids = (await session.execute(select(VoiceSession.id))).scalars().all()
        assert old_session not in ids
        assert recent_session in ids
        assert (await session.execute(select(VoiceAudioArtifact))).scalars().all() == []
        run = (await session.execute(select(RetentionRun))).scalar_one()
        assert run.status == RetentionRunStatus.COMPLETED
        assert run.retention_days == DAYS
        assert run.sessions_deleted == 1
        tenant_row = (await session.execute(select(RetentionRunTenant))).scalar_one()
        assert tenant_row.tenant_id == tenant_id
        assert tenant_row.sessions_deleted == 1


@pytest.mark.asyncio
async def test_recent_sibling_protects_shared_conversation(retention_factory):
    tenant_id, actor_id = await _seed_base(retention_factory)
    conv = await _add_conversation(retention_factory, tenant_id)
    old_session = await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=conv,
        completed_at=OLD,
    )
    await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=conv,
        completed_at=RECENT,
    )

    await run_retention(
        session_factory=retention_factory,
        now=NOW,
        retention_days=DAYS,
        audio_root="/tmp/helix-retention-noop",
        acquire_lock=False,
    )

    async with retention_factory() as session:
        ids = (await session.execute(select(VoiceSession.id))).scalars().all()
        assert old_session in ids


@pytest.mark.asyncio
async def test_second_run_is_noop_and_reuses_window(retention_factory):
    tenant_id, actor_id = await _seed_base(retention_factory)
    conv = await _add_conversation(retention_factory, tenant_id)
    await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=conv,
        completed_at=OLD,
    )
    kwargs = {
        "session_factory": retention_factory,
        "now": NOW,
        "retention_days": DAYS,
        "audio_root": "/tmp/helix-retention-noop",
        "acquire_lock": False,
    }
    first = await run_retention(**kwargs)
    second = await run_retention(**kwargs)

    assert first.sessions_deleted == 1
    assert second.sessions_deleted == 0
    assert second.run_id == first.run_id
    async with retention_factory() as session:
        assert len((await session.execute(select(RetentionRun))).scalars().all()) == 1


@pytest.mark.asyncio
async def test_zero_days_with_waiver_disables_purge(retention_factory, monkeypatch):

    monkeypatch.setattr(settings, "RETENTION_WAIVER_REASON", "operator-approved waiver (test)")
    tenant_id, actor_id = await _seed_base(retention_factory)
    conv = await _add_conversation(retention_factory, tenant_id)
    session_id = await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=conv,
        completed_at=OLD,
    )

    report = await run_retention(
        session_factory=retention_factory,
        now=NOW,
        retention_days=0,
        acquire_lock=False,
    )

    assert report.status == "disabled"
    assert report.retention_days == 0
    async with retention_factory() as session:
        assert session_id in (await session.execute(select(VoiceSession.id))).scalars().all()


@pytest.mark.asyncio
async def test_zero_days_without_waiver_raises(retention_factory, monkeypatch):

    monkeypatch.setattr(settings, "RETENTION_WAIVER_REASON", "")
    tenant_id, actor_id = await _seed_base(retention_factory)
    conv = await _add_conversation(retention_factory, tenant_id)
    await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=conv,
        completed_at=OLD,
    )
    with pytest.raises(ValueError, match="retention days must be"):
        await run_retention(
            session_factory=retention_factory,
            now=NOW,
            retention_days=0,
            acquire_lock=False,
        )


@pytest.mark.asyncio
async def test_unlink_failure_is_audited_and_retryable(retention_factory, monkeypatch, tmp_path):
    tenant_id, actor_id = await _seed_base(retention_factory)
    conv = await _add_conversation(retention_factory, tenant_id)
    session_id = await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=conv,
        completed_at=OLD,
    )
    artifact_id = await _add_artifact(
        retention_factory,
        tenant_id=tenant_id,
        session_id=session_id,
        created_at=OLD,
        storage_key=f"{tenant_id}/{session_id}.pcm",
    )

    def _fail(root, key):
        raise OSError("disk gone")

    monkeypatch.setattr(retention_module, "unlink_artifact", _fail)
    report = await run_retention(
        session_factory=retention_factory,
        now=NOW,
        retention_days=DAYS,
        audio_root=str(tmp_path),
        acquire_lock=False,
    )

    assert report.status == RetentionRunStatus.PARTIAL
    assert report.failures == 1
    assert report.audio_files_deleted == 0
    async with retention_factory() as session:
        artifact = (
            await session.execute(
                select(VoiceAudioArtifact).where(VoiceAudioArtifact.id == artifact_id)
            )
        ).scalar_one()
        assert artifact.state == AudioArtifactState.READY
        assert artifact.error_code == "unlink_failed"
        assert artifact.session_id is None  # session purged, row kept for retry


@pytest.mark.asyncio
async def test_bad_storage_key_is_audited_not_fatal(retention_factory, tmp_path):
    """A malformed/escaping storage key raises ValueError in unlink_artifact.

    That must be recorded as a retryable failure, never abort the whole run.
    """
    tenant_id, actor_id = await _seed_base(retention_factory)
    conv = await _add_conversation(retention_factory, tenant_id)
    session_id = await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=conv,
        completed_at=OLD,
    )
    artifact_id = await _add_artifact(
        retention_factory,
        tenant_id=tenant_id,
        session_id=session_id,
        created_at=OLD,
        storage_key="../../escape.pcm",
    )

    report = await run_retention(
        session_factory=retention_factory,
        now=NOW,
        retention_days=DAYS,
        audio_root=str(tmp_path),
        acquire_lock=False,
    )

    assert report.status == RetentionRunStatus.PARTIAL
    assert report.failures == 1
    async with retention_factory() as session:
        artifact = (
            await session.execute(
                select(VoiceAudioArtifact).where(VoiceAudioArtifact.id == artifact_id)
            )
        ).scalar_one()
        assert artifact.state == AudioArtifactState.READY
        assert artifact.error_code == "unlink_failed"


@pytest.mark.asyncio
async def test_store_audio_appends_and_registers(retention_factory, monkeypatch, tmp_path):
    tenant_id, actor_id = await _seed_base(retention_factory)
    conv = await _add_conversation(retention_factory, tenant_id)
    session_id = await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=conv,
        completed_at=RECENT,
    )
    monkeypatch.setattr(settings, "VOICE_STORE_AUDIO", True)

    async with retention_factory() as session:
        await store_audio_frame(
            session, tenant_id=tenant_id, session_id=session_id, audio=b"abc", root=str(tmp_path)
        )
        await store_audio_frame(
            session, tenant_id=tenant_id, session_id=session_id, audio=b"def", root=str(tmp_path)
        )

    data = (tmp_path / str(tenant_id) / f"{session_id}.pcm").read_bytes()
    assert data == b"abcdef"
    async with retention_factory() as session:
        rows = (await session.execute(select(VoiceAudioArtifact))).scalars().all()
        assert len(rows) == 1
        assert rows[0].state == AudioArtifactState.READY


@pytest.mark.asyncio
async def test_advisory_lock_skip(retention_factory, monkeypatch):
    @asynccontextmanager
    async def _held(*_args, **_kwargs):
        yield False

    monkeypatch.setattr(retention_module, "_advisory_lock", _held)
    report = await run_retention(
        session_factory=retention_factory,
        now=NOW,
        retention_days=DAYS,
    )
    assert report.status == "skipped"
    assert report.sessions_deleted == 0


def test_artifact_path_cannot_escape_root(tmp_path):
    with pytest.raises(ValueError):
        artifact_path(str(tmp_path), "../escape.pcm")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected_exit"),
    [
        (RetentionRunStatus.COMPLETED, 0),
        (RetentionRunStatus.PARTIAL, 1),
        ("skipped", 0),
        ("disabled", 0),
    ],
)
async def test_cli_exit_code_signals_partial_runs(monkeypatch, status, expected_exit):
    """A partial purge must fail the scheduler's run, not just log about it."""

    async def _fake_run(**_kwargs):
        return retention_module.RetentionReport(status=status, retention_days=DAYS, failures=1)

    monkeypatch.setattr(retention_module, "run_retention", _fake_run)
    try:
        await retention_module._cli()
    except SystemExit as exc:
        exit_code = exc.code
    else:
        exit_code = 0
    assert exit_code == expected_exit


# --- R1-D loop mode ---------------------------------------------------------


def test_loop_requested_detection(monkeypatch):
    from app.services import retention as r

    monkeypatch.delenv("RETENTION_LOOP", raising=False)
    monkeypatch.setattr("sys.argv", ["python -m app.services.retention"])
    assert r._loop_requested() is False
    monkeypatch.setattr("sys.argv", ["python -m app.services.retention", "--loop"])
    assert r._loop_requested() is True
    monkeypatch.setattr("sys.argv", ["python -m app.services.retention", "-l"])
    assert r._loop_requested() is True
    monkeypatch.setattr("sys.argv", ["python -m app.services.retention"])
    monkeypatch.setenv("RETENTION_LOOP", "1")
    assert r._loop_requested() is True


def test_loop_interval_default_and_floor(monkeypatch):
    from app.services import retention as r

    monkeypatch.delenv("RETENTION_LOOP_INTERVAL_SECONDS", raising=False)
    assert r._loop_interval_seconds() == 3600  # 1h default
    monkeypatch.setenv("RETENTION_LOOP_INTERVAL_SECONDS", "10")
    assert r._loop_interval_seconds() == 10
    monkeypatch.setenv("RETENTION_LOOP_INTERVAL_SECONDS", "not-a-number")
    assert r._loop_interval_seconds() == 3600
    monkeypatch.setenv("RETENTION_LOOP_INTERVAL_SECONDS", "-5")
    assert r._loop_interval_seconds() == 1  # floor


def test_jitter_stays_within_ten_percent():
    from app.services import retention as r

    for _ in range(200):
        value = r._jittered(100)
        assert 90.0 <= value <= 110.0


@pytest.mark.asyncio
async def test_sigterm_exits_loop_cleanly(retention_factory, monkeypatch):
    """SIGTERM during the loop stops cleanly and returns."""
    import asyncio

    from app.services import retention as r

    monkeypatch.setattr(r, "_loop_requested", lambda: True)
    monkeypatch.setenv("RETENTION_LOOP_INTERVAL_SECONDS", "3600")

    runs = {"n": 0}

    async def fake_once(*, exit_on_partial: bool = True):
        runs["n"] += 1
        return None

    monkeypatch.setattr(r, "_run_once_and_exit", fake_once)

    original_install = r._install_signal_handlers

    def install_and_stop(stop, loop):
        original_install(stop, loop)
        loop.call_later(0.01, stop.set)  # SIGTERM-like

    monkeypatch.setattr(r, "_install_signal_handlers", install_and_stop)

    # _cli has no explicit args; drive it.
    monkeypatch.setattr("sys.argv", ["python -m app.services.retention", "--loop"])
    await asyncio.wait_for(r._cli(), timeout=5.0)
    assert runs["n"] >= 1


@pytest.mark.asyncio
async def test_loop_reentry_when_lock_held_elsewhere(retention_factory, monkeypatch):
    """R1-D: in loop mode, a tick that finds the advisory lock held elsewhere
    is a clean no-op (skipped), and the loop re-enters on the next tick."""
    import asyncio

    from app.core.config import settings
    from app.services import retention as r

    monkeypatch.setattr(settings, "RETENTION_WAIVER_REASON", "")
    monkeypatch.setenv("RETENTION_LOOP_INTERVAL_SECONDS", "1")

    results = []

    real_run_retention = r.run_retention

    async def spy_run_retention(*args, **kwargs):
        rep = await real_run_retention(*args, **kwargs)
        results.append(rep.status)
        return rep

    monkeypatch.setattr(r, "run_retention", spy_run_retention)

    # Hold the advisory lock on a *separate* connection (retention uses psycopg
    # on its own connection), then run a loop tick.
    import psycopg

    from app.services.retention import _psycopg_dsn

    dsn = _psycopg_dsn(settings.DATABASE_URL)
    assert dsn, "test requires PostgreSQL"
    holder = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
    try:
        await holder.execute("SELECT pg_try_advisory_lock(%s)", (r.LOCK_KEY,))
        # One tick should be skipped because another connection holds the lock.
        async with asyncio.timeout(15):
            await r._run_once_and_exit(exit_on_partial=False)
        await holder.execute("SELECT pg_advisory_unlock(%s)", (r.LOCK_KEY,))
    finally:
        await holder.close()

    # Re-enter after release: a second tick can acquire the lock.
    async with asyncio.timeout(15):
        await r._run_once_and_exit(exit_on_partial=False)

    statuses = [str(s) for s in results]
    assert "skipped" in statuses, f"expected a skipped tick when lock held, got {statuses}"


@pytest.mark.asyncio
async def test_tenant_a_cannot_delete_tenant_b_rows():
    """R1-E / G7: a purge under tenant A's RLS context never deletes tenant
    B's rows. Requires real PostgreSQL RLS; not run on SQLite."""

    # Build a real-PG engine for this test only.
    pg_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
    if "sqlite" in pg_url or not pg_url.startswith("postgresql"):
        pytest.skip("R1-E RLS cross-tenant test requires real PostgreSQL")
    engine = create_async_engine(pg_url, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    retention_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        # Run under a NON-SUPERUSER runtime role so RLS is actually enforced
        # (postgres is superuser + BYPASSRLS). The test table owner is
        # `postgres`; `helix_runtime_test` has NOBYPASSRLS.
        async with engine.begin() as conn:
            # Need table privileges for the probe role in a throwaway DB; grant
            # (as superuser/postgres, before dropping role).
            await conn.execute(
                text("GRANT SELECT, INSERT, DELETE, UPDATE ON voice_sessions TO helix_runtime_test")
            )
            await conn.execute(text("GRANT SELECT, INSERT ON tenants TO helix_runtime_test"))
            await conn.execute(text("GRANT SELECT, INSERT ON conversations TO helix_runtime_test"))
        await _run_cross_tenant_assertion(retention_factory, run_role="helix_runtime_test")
    finally:
        await engine.dispose()


async def _reset_role(session):
    try:
        await session.execute(text("RESET ROLE"))
    except Exception:
        pass


async def _run_cross_tenant_assertion(retention_factory, *, run_role=None):
    from sqlalchemy import select, text

    tenant_a, actor_a = await _seed_base(retention_factory)
    conv_a = await _add_conversation(retention_factory, tenant_a)
    await _add_session(
        retention_factory,
        tenant_id=tenant_a,
        actor_id=actor_a,
        conversation_id=conv_a,
        completed_at=OLD,
    )
    async with retention_factory() as s:
        tenant_b = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO tenants "
                "(id, name, domain, is_active, settings, created_at, updated_at) "
                "VALUES (:id, 'retention-tenant-b', :dom, true, "
                "'{}'::jsonb, now(), now())"
            ),
            {"id": str(tenant_b), "dom": f"retention-tenant-b-{tenant_b}.example"},
        )
        await s.commit()
    conv_b = await _add_conversation(retention_factory, tenant_b)
    session_b = await _add_session(
        retention_factory,
        tenant_id=tenant_b,
        actor_id=actor_a,
        conversation_id=conv_b,
        completed_at=OLD,
    )

    # Run a purge under TENANT A's context only (not retention_tenant_ids()).
    from app.db.tenant_context import set_tenant_context

    async with retention_factory() as session:
        await _reset_role(session)
        if run_role:
            await session.execute(text(f"SET ROLE {run_role}"))
        await set_tenant_context(session, str(tenant_a))
        # Delete everything visible under tenant A's RLS context. If RLS is
        # effective, tenant B's rows are invisible and untouched.
        await session.execute(text("DELETE FROM voice_sessions"))
        await session.commit()

    # Tenant B's row survived A's purge: in B's own RLS context it is present.
    async with retention_factory() as session:
        await _reset_role(session)
        if run_role:
            await session.execute(text(f"SET ROLE {run_role}"))
        await set_tenant_context(session, str(tenant_b))
        ids_b = set((await session.execute(select(VoiceSession.id))).scalars().all())
    assert session_b in ids_b, (
        f"tenant B's row must still exist after tenant A's purge; B sees {ids_b}"
    )


async def _add_audit_event(
    factory,
    *,
    tenant_id: uuid.UUID,
    description: str = "pre-existing audit row",
    details: dict | None = None,
) -> uuid.UUID:
    async with factory() as session:
        row = AuditEvent(
            tenant_id=tenant_id,
            actor_type="system",
            action="test.audit",
            resource_type="retention_test",
            description=description,
            details=details or {},
            category="system",
        )
        session.add(row)
        await session.flush()
        event_id = row.id
        await session.commit()
        return event_id


@pytest.mark.asyncio
async def test_purge_preserves_audit_events_and_does_not_leak_transcript(retention_factory):
    """G18 guard: retention must not delete audit history nor copy transcript
    content into audit_events. Audit redaction/horizon (G18) remains open; this
    proves the purge does not make it worse.
    """
    tenant_id, actor_id = await _seed_base(retention_factory)
    conv = await _add_conversation(retention_factory, tenant_id)
    await _add_session(
        retention_factory,
        tenant_id=tenant_id,
        actor_id=actor_id,
        conversation_id=conv,
        completed_at=OLD,
    )
    marker = "TRANSCRIPT-LEAK-MARKER-9f3c"
    async with retention_factory() as session:
        session.add(
            Message(
                conversation_id=conv,
                sender_type="user",
                content=marker,
                channel="voice",
                is_transcribed=True,
                timestamp=OLD,
            )
        )
        await session.commit()
    event_id = await _add_audit_event(
        retention_factory,
        tenant_id=tenant_id,
        description="audit before retention",
        details={"note": "must survive the purge"},
    )

    report = await run_retention(
        session_factory=retention_factory,
        now=NOW,
        retention_days=DAYS,
        audio_root="/tmp/helix-retention-audit",
        acquire_lock=False,
    )
    assert report.status == RetentionRunStatus.COMPLETED

    async with retention_factory() as session:
        events = (await session.execute(select(AuditEvent))).scalars().all()
        # Audit history is not purged by retention.
        assert event_id in {event.id for event in events}
        # No transcript content leaked into any audit row's text/JSON fields.
        for event in events:
            haystack = f"{event.description or ''} {event.details or {}}"
            assert marker not in haystack


# ---------------------------------------------------------------------------
# G16: non-voice chat messages and conversations
# ---------------------------------------------------------------------------


async def _add_chat_conversation(
    factory,
    *,
    tenant_id: uuid.UUID,
    when: datetime,
    channel: str = "chat",
) -> uuid.UUID:
    async with factory() as session:
        row = Conversation(
            tenant_id=tenant_id,
            channel=channel,
            status="ended",
            started_at=when,
            ended_at=when,
            created_at=when,
            updated_at=when,
        )
        session.add(row)
        await session.flush()
        conversation_id = row.id
        await session.commit()
        return conversation_id


async def _add_chat_message(
    factory,
    *,
    conversation_id: uuid.UUID,
    content: str,
    timestamp: datetime,
) -> uuid.UUID:
    async with factory() as session:
        row = Message(
            conversation_id=conversation_id,
            sender_type="customer",
            content=content,
            channel="chat",
            is_transcribed=False,
            timestamp=timestamp,
        )
        session.add(row)
        await session.flush()
        message_id = row.id
        await session.commit()
        return message_id


async def _add_approval(
    factory,
    *,
    tenant_id: uuid.UUID,
    requester_id: uuid.UUID,
    conversation_id: uuid.UUID,
    status: str = ApprovalStatus.PENDING,
) -> uuid.UUID:
    async with factory() as session:
        row = Approval(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            requester_id=requester_id,
            action_type="tool_use",
            action_description="test approval",
            status=status,
        )
        session.add(row)
        await session.flush()
        approval_id = row.id
        await session.commit()
        return approval_id


async def _add_dispatch(
    factory,
    *,
    tenant_id: uuid.UUID,
    approval_id: uuid.UUID,
    conversation_id: uuid.UUID,
    status: str = DispatchStatus.PENDING,
) -> uuid.UUID:
    async with factory() as session:
        row = ResumeDispatch(
            tenant_id=tenant_id,
            approval_id=approval_id,
            conversation_id=conversation_id,
            turn_index=0,
            execution_thread=f"agent-{tenant_id}-{conversation_id}-t0",
            idempotency_key=f"resume:{approval_id}:0",
            status=status,
            attempts=0,
        )
        session.add(row)
        await session.flush()
        dispatch_id = row.id
        await session.commit()
        return dispatch_id


@pytest.mark.asyncio
async def test_chat_purges_old_keeps_recent(retention_factory):
    """G16: old non-voice messages and fully expired conversations go; recent
    content stays. The tenant audit carries counts only, never message text."""
    tenant_id, actor_id = await _seed_base(retention_factory)
    old_conv = await _add_chat_conversation(retention_factory, tenant_id=tenant_id, when=OLD)
    recent_conv = await _add_chat_conversation(retention_factory, tenant_id=tenant_id, when=RECENT)
    old_message = await _add_chat_message(
        retention_factory,
        conversation_id=old_conv,
        content="OLD-CHAT-MARKER-7a1",
        timestamp=OLD,
    )
    recent_message = await _add_chat_message(
        retention_factory,
        conversation_id=recent_conv,
        content="recent chat",
        timestamp=RECENT,
    )

    report = await run_retention(
        session_factory=retention_factory,
        now=NOW,
        retention_days=DAYS,
        chat_retention_days=DAYS,
        acquire_lock=False,
    )

    assert report.status == RetentionRunStatus.COMPLETED
    assert report.chat_messages_deleted == 1
    assert report.conversations_deleted == 1
    async with retention_factory() as session:
        conversation_ids = set((await session.execute(select(Conversation.id))).scalars().all())
        message_ids = set((await session.execute(select(Message.id))).scalars().all())
        event = (
            await session.execute(
                select(AuditEvent).where(AuditEvent.action == "retention.chat_purge")
            )
        ).scalar_one()
    assert old_conv not in conversation_ids
    assert recent_conv in conversation_ids
    assert old_message not in message_ids
    assert recent_message in message_ids
    assert event.details["messages_deleted"] == 1
    assert event.details["conversations_deleted"] == 1
    assert "OLD-CHAT-MARKER-7a1" not in str(event.details)


@pytest.mark.asyncio
async def test_chat_open_approval_and_pending_outbox_protect_conversation(retention_factory):
    """G16: a conversation with an open approval or a non-terminal outbox row
    is never deleted, even when all of its content is old."""
    tenant_id, actor_id = await _seed_base(retention_factory)
    approval_conv = await _add_chat_conversation(retention_factory, tenant_id=tenant_id, when=OLD)
    outbox_conv = await _add_chat_conversation(retention_factory, tenant_id=tenant_id, when=OLD)
    approval_message = await _add_chat_message(
        retention_factory, conversation_id=approval_conv, content="pending approval", timestamp=OLD
    )
    outbox_message = await _add_chat_message(
        retention_factory, conversation_id=outbox_conv, content="pending outbox", timestamp=OLD
    )
    await _add_approval(
        retention_factory,
        tenant_id=tenant_id,
        requester_id=actor_id,
        conversation_id=approval_conv,
        status=ApprovalStatus.PENDING,
    )
    # A terminal approval plus a still-pending dispatch: the outbox protects it.
    terminal_approval = await _add_approval(
        retention_factory,
        tenant_id=tenant_id,
        requester_id=actor_id,
        conversation_id=outbox_conv,
        status=ApprovalStatus.APPROVED,
    )
    await _add_dispatch(
        retention_factory,
        tenant_id=tenant_id,
        approval_id=terminal_approval,
        conversation_id=outbox_conv,
        status=DispatchStatus.PENDING,
    )

    report = await run_retention(
        session_factory=retention_factory,
        now=NOW,
        retention_days=DAYS,
        chat_retention_days=DAYS,
        acquire_lock=False,
    )

    assert report.conversations_deleted == 0
    async with retention_factory() as session:
        conversation_ids = set((await session.execute(select(Conversation.id))).scalars().all())
        message_ids = set((await session.execute(select(Message.id))).scalars().all())
    assert {approval_conv, outbox_conv} <= conversation_ids
    assert {approval_message, outbox_message} <= message_ids


@pytest.mark.asyncio
async def test_chat_second_run_is_noop(retention_factory):
    """G16: a second run over the same window deletes nothing and does not
    duplicate the tenant audit row."""
    tenant_id, actor_id = await _seed_base(retention_factory)
    conversation_id = await _add_chat_conversation(retention_factory, tenant_id=tenant_id, when=OLD)
    await _add_chat_message(
        retention_factory, conversation_id=conversation_id, content="old", timestamp=OLD
    )
    kwargs = {
        "session_factory": retention_factory,
        "now": NOW,
        "retention_days": DAYS,
        "chat_retention_days": DAYS,
        "acquire_lock": False,
    }
    first = await run_retention(**kwargs)
    second = await run_retention(**kwargs)

    assert first.chat_messages_deleted == 1
    assert first.conversations_deleted == 1
    assert second.chat_messages_deleted == 0
    assert second.conversations_deleted == 0
    assert second.run_id == first.run_id
    async with retention_factory() as session:
        events = (
            (
                await session.execute(
                    select(AuditEvent).where(AuditEvent.action == "retention.chat_purge")
                )
            )
            .scalars()
            .all()
        )
    assert len(events) == 1


@pytest.mark.asyncio
async def test_chat_tenant_a_cannot_delete_tenant_b_rows():
    """G16: a purge under tenant A's RLS context never reaches tenant B.

    ``messages`` has no RLS of its own (tenant is enforced through
    ``conversations``), so this proves the conversation subquery is what keeps
    the delete tenant-scoped. Requires real PostgreSQL RLS."""
    pg_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
    if "sqlite" in pg_url or not pg_url.startswith("postgresql"):
        pytest.skip("G16 chat cross-tenant test requires real PostgreSQL")
    engine = create_async_engine(pg_url, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    retention_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("GRANT SELECT, INSERT, DELETE, UPDATE ON conversations TO helix_runtime_test")
            )
            await conn.execute(
                text("GRANT SELECT, INSERT, DELETE, UPDATE ON messages TO helix_runtime_test")
            )
        tenant_a, actor_a = await _seed_base(retention_factory)
        conv_a = await _add_chat_conversation(retention_factory, tenant_id=tenant_a, when=OLD)
        await _add_chat_message(
            retention_factory, conversation_id=conv_a, content="tenant-a", timestamp=OLD
        )
        async with retention_factory() as s:
            tenant_b = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO tenants "
                    "(id, name, domain, is_active, settings, created_at, updated_at) "
                    "VALUES (:id, 'chat-retention-tenant-b', :dom, true, "
                    "'{}'::jsonb, now(), now())"
                ),
                {"id": str(tenant_b), "dom": f"chat-retention-b-{tenant_b}.example"},
            )
            await s.commit()
        conv_b = await _add_chat_conversation(retention_factory, tenant_id=tenant_b, when=OLD)
        msg_b = await _add_chat_message(
            retention_factory, conversation_id=conv_b, content="tenant-b", timestamp=OLD
        )

        from app.db.tenant_context import set_tenant_context

        async with retention_factory() as session:
            await session.execute(text("SET ROLE helix_runtime_test"))
            await set_tenant_context(session, str(tenant_a))
            # Same shape as the chat purge: messages are scoped by the visible
            # conversations, so RLS on conversations bounds the delete.
            await session.execute(
                text("DELETE FROM messages WHERE conversation_id IN (SELECT id FROM conversations)")
            )
            await session.execute(text("DELETE FROM conversations"))
            await session.commit()

        async with retention_factory() as session:
            await session.execute(text("RESET ROLE"))
            await session.execute(text("SET ROLE helix_runtime_test"))
            await set_tenant_context(session, str(tenant_b))
            conversation_ids_b = set(
                (await session.execute(select(Conversation.id))).scalars().all()
            )
            message_ids_b = set((await session.execute(select(Message.id))).scalars().all())
        assert conv_b in conversation_ids_b, (
            f"tenant B's conversation must survive tenant A's purge; B sees {conversation_ids_b}"
        )
        assert msg_b in message_ids_b
    finally:
        await engine.dispose()
