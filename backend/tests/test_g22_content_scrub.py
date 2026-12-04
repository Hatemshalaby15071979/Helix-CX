"""R9-C/G22: content-column scrub, legal hold, and pre-G18 audit details scrub.

All rows are synthetic. The real-DB fixtures come from test_retention.py; no
production database is ever scrubbed by these tests.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models import Approval, AuditEvent, Interaction, ResumeDispatch, RetentionRun
from app.models.approval import ApprovalStatus
from app.models.interaction import InteractionStatus
from app.models.resume_dispatch import DispatchStatus
from app.services.retention import (
    REDACTION_MARKER,
    _protected_conversation_ids,
    _purge_chat_tenant,
    _scrub_content_tenant,
    run_retention,
    scrub_audit_details,
)
from tests.test_retention import (
    _add_approval,
    _add_chat_conversation,
    _add_dispatch,
    _admin_url,
    _alembic_upgrade,
    _ensure_rls_runtime_role,
    _fresh_hmac_secret,
    _plain_db_url,
    _seed_base,
    _sqlalchemy_db_url,
)

NOW = datetime.now(UTC)
OLD = NOW - timedelta(days=120)
RECENT = NOW - timedelta(days=1)
CUTOFF = NOW - timedelta(days=90)
SECRET_TEXT = "UNIQUE-CUSTOMER-PHRASE-DO-NOT-LEAK"


@pytest_asyncio.fixture
async def g22_db(monkeypatch):
    """Throwaway PostgreSQL database with the full RLS migration chain."""
    base = os.environ.get("TEST_DATABASE_URL", "")
    if not base.startswith("postgresql+asyncpg://"):
        pytest.skip("PostgreSQL required for RLS tests")
    await _ensure_rls_runtime_role()
    secret = _fresh_hmac_secret()
    name = f"g22_test_{uuid.uuid4().hex[:12]}"
    conn = await asyncpg.connect(_admin_url())
    await conn.execute(f'CREATE DATABASE "{name}"')
    await conn.close()
    try:
        result = _alembic_upgrade(name, secret)
        if result.returncode != 0:
            raise RuntimeError(f"Alembic upgrade failed: {result.stderr}\n{result.stdout}")
        monkeypatch.setattr(settings, "TENANT_CONTEXT_HMAC_SECRET", secret)
        conn = await asyncpg.connect(_plain_db_url(name))
        await conn.execute("GRANT USAGE ON SCHEMA app TO helix_runtime_test")
        await conn.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE "
            "ON voice_sessions, conversations, messages TO helix_runtime_test"
        )
        await conn.execute("GRANT SELECT, INSERT ON tenants TO helix_runtime_test")
        await conn.close()
        yield name
    finally:
        conn = await asyncpg.connect(_admin_url())
        await conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = $1", name
        )
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        await conn.close()


@pytest_asyncio.fixture
async def scrub_factory(g22_db):
    db_url = _sqlalchemy_db_url(g22_db)
    engine = create_async_engine(db_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _add_interaction(
    factory,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    when: datetime,
    status: str = InteractionStatus.COMPLETED,
    approval_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> uuid.UUID:
    async with factory() as session:
        row = Interaction(
            tenant_id=tenant_id,
            agent_id=user_id,
            tool_name="sensitive_tool",
            status=status,
            started_at=when,
            completed_at=when,
            approval_id=approval_id,
            conversation_id=conversation_id,
            tool_parameters={"customer": SECRET_TEXT},
            result={"output": SECRET_TEXT},
            error_message=SECRET_TEXT,
        )
        session.add(row)
        await session.flush()
        row_id = row.id
        await session.commit()
        return row_id


async def _fill_approval_content(factory, approval_id: uuid.UUID, when: datetime) -> None:
    async with factory() as session:
        await session.execute(
            update(Approval)
            .where(Approval.id == approval_id)
            .values(
                requested_at=when,
                action_description=SECRET_TEXT,
                action_details={"customer": SECRET_TEXT},
                tool_parameters={"customer": SECRET_TEXT},
                before_state={"data": SECRET_TEXT},
                after_state={"data": SECRET_TEXT},
                approver_notes=SECRET_TEXT,
                status=ApprovalStatus.APPROVED,
            )
        )
        await session.commit()


async def _content_of(factory, approval_id: uuid.UUID, interaction_id: uuid.UUID) -> str:
    async with factory() as session:
        a = (await session.execute(select(Approval).where(Approval.id == approval_id))).scalar_one()
        i = (
            await session.execute(select(Interaction).where(Interaction.id == interaction_id))
        ).scalar_one()
        return " ".join(
            str(v)
            for v in (
                a.action_description,
                a.action_details,
                a.tool_parameters,
                a.before_state,
                a.after_state,
                a.approver_notes,
                i.tool_parameters,
                i.result,
                i.error_message,
            )
        )


async def _two_rows(factory, tenant_id: uuid.UUID, user_id: uuid.UUID, when: datetime):
    conversation_id = await _add_chat_conversation(factory, tenant_id=tenant_id, when=when)
    approval_id = await _add_approval(
        factory,
        tenant_id=tenant_id,
        requester_id=user_id,
        conversation_id=conversation_id,
        status=ApprovalStatus.APPROVED,
    )
    await _fill_approval_content(factory, approval_id, when)
    interaction_id = await _add_interaction(
        factory, tenant_id=tenant_id, user_id=user_id, when=when
    )
    return approval_id, interaction_id


@pytest.mark.asyncio
async def test_g22_old_scrubbed_recent_kept_and_no_original_text(scrub_factory):
    factory = scrub_factory
    tenant, user = await _seed_base(factory)
    old_a, old_i = await _two_rows(factory, tenant, user, OLD)
    new_a, new_i = await _two_rows(factory, tenant, user, RECENT)

    counts = await _scrub_content_tenant(
        factory(),
        tenant_id=tenant,
        approval_cutoff=CUTOFF,
        interaction_cutoff=CUTOFF,
        batch_size=100,
    )
    assert (counts.approvals_scrubbed, counts.interactions_scrubbed) == (1, 1)
    async with factory() as session:
        old_approval = (
            await session.execute(select(Approval).where(Approval.id == old_a))
        ).scalar_one()
        new_approval = (
            await session.execute(select(Approval).where(Approval.id == new_a))
        ).scalar_one()
        old_interaction = (
            await session.execute(select(Interaction).where(Interaction.id == old_i))
        ).scalar_one()
        new_interaction = (
            await session.execute(select(Interaction).where(Interaction.id == new_i))
        ).scalar_one()
        assert old_approval.scrubbed_at is not None and new_approval.scrubbed_at is None
        assert old_interaction.scrubbed_at is not None and new_interaction.scrubbed_at is None
        assert old_approval.status == ApprovalStatus.APPROVED
        assert old_approval.tool_name == new_approval.tool_name
        assert old_approval.action_description == REDACTION_MARKER
        assert old_approval.action_details is None and old_approval.before_state is None
        assert old_interaction.result is None and old_interaction.error_message == REDACTION_MARKER
    assert SECRET_TEXT not in await _content_of(factory, old_a, old_i)
    assert SECRET_TEXT in await _content_of(factory, new_a, new_i)


@pytest.mark.asyncio
async def test_g22_open_approval_and_outbox_protected(scrub_factory):
    factory = scrub_factory
    tenant, user = await _seed_base(factory)
    conversation = await _add_chat_conversation(factory, tenant_id=tenant, when=OLD)
    pending_id = await _add_approval(
        factory,
        tenant_id=tenant,
        requester_id=user,
        conversation_id=conversation,
        status=ApprovalStatus.PENDING,
    )
    await _fill_approval_content(factory, pending_id, OLD)
    protected_interaction = await _add_interaction(
        factory,
        tenant_id=tenant,
        user_id=user,
        when=OLD,
        approval_id=pending_id,
        conversation_id=conversation,
    )
    dispatch_id = await _add_dispatch(
        factory,
        tenant_id=tenant,
        approval_id=pending_id,
        conversation_id=conversation,
        status=DispatchStatus.CLAIMED,
    )
    await _scrub_content_tenant(
        factory(),
        tenant_id=tenant,
        approval_cutoff=CUTOFF,
        interaction_cutoff=CUTOFF,
        batch_size=100,
    )
    assert SECRET_TEXT in await _content_of(factory, pending_id, protected_interaction)
    async with factory() as session:
        assert conversation in await _protected_conversation_ids(session, tenant)
        assert (
            await session.execute(
                select(ResumeDispatch.status).where(ResumeDispatch.id == dispatch_id)
            )
        ).scalar_one() == DispatchStatus.CLAIMED


@pytest.mark.asyncio
async def test_g22_second_run_is_noop(scrub_factory):
    factory = scrub_factory
    tenant, user = await _seed_base(factory)
    approval_id, interaction_id = await _two_rows(factory, tenant, user, OLD)
    kwargs = {
        "tenant_id": tenant,
        "approval_cutoff": CUTOFF,
        "interaction_cutoff": CUTOFF,
        "batch_size": 100,
    }
    first = await _scrub_content_tenant(factory(), **kwargs)
    second = await _scrub_content_tenant(factory(), **kwargs)
    assert first.approvals_scrubbed == 1 and first.interactions_scrubbed == 1
    assert (second.approvals_scrubbed, second.interactions_scrubbed) == (0, 0)
    assert SECRET_TEXT not in await _content_of(factory, approval_id, interaction_id)


@pytest.mark.asyncio
async def test_g22_tenant_a_never_touches_tenant_b(scrub_factory):
    factory = scrub_factory
    tenant_a, user_a = await _seed_base(factory)
    tenant_b, user_b = await _seed_base(factory)
    a_approval, a_interaction = await _two_rows(factory, tenant_a, user_a, OLD)
    b_approval, b_interaction = await _two_rows(factory, tenant_b, user_b, OLD)
    await _scrub_content_tenant(
        factory(),
        tenant_id=tenant_a,
        approval_cutoff=CUTOFF,
        interaction_cutoff=CUTOFF,
        batch_size=100,
    )
    assert SECRET_TEXT not in await _content_of(factory, a_approval, a_interaction)
    assert SECRET_TEXT in await _content_of(factory, b_approval, b_interaction)


@pytest.mark.asyncio
async def test_g22_legal_hold_blocks_delete_and_scrub(scrub_factory, monkeypatch):
    factory = scrub_factory
    tenant, user = await _seed_base(factory)
    approval_id, interaction_id = await _two_rows(factory, tenant, user, OLD)
    monkeypatch.setattr(settings, "LEGAL_HOLD", True)
    report = await run_retention(
        session_factory=factory,
        now=NOW,
        acquire_lock=False,
        retention_days=1,
        chat_retention_days=1,
        outbox_retention_days=1,
    )
    assert report.status == "held"
    assert (report.approvals_scrubbed, report.interactions_scrubbed) == (0, 0)
    assert SECRET_TEXT in await _content_of(factory, approval_id, interaction_id)
    async with factory() as session:
        run = (
            await session.execute(select(RetentionRun).where(RetentionRun.id == report.run_id))
        ).scalar_one()
        assert run.status == "held"


@pytest.mark.asyncio
async def test_g22_checkpoint_protected_until_conversation_purgeable(scrub_factory):
    factory = scrub_factory
    tenant, user = await _seed_base(factory)
    conversation = await _add_chat_conversation(factory, tenant_id=tenant, when=OLD)
    thread = f"agent-{tenant}-{conversation}-t0"

    async def add_checkpoint() -> None:
        async with factory() as session:
            await session.execute(
                text(
                    "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, "
                    "checkpoint, metadata) VALUES (:thread, '', 'cp1', '{}'::jsonb, '{}'::jsonb) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"thread": thread},
            )
            await session.commit()

    async def checkpoint_count() -> int:
        async with factory() as session:
            return int(
                (
                    await session.execute(
                        text("SELECT count(*) FROM checkpoints WHERE thread_id = :thread"),
                        {"thread": thread},
                    )
                ).scalar_one()
            )

    await add_checkpoint()
    approval_id = await _add_approval(
        factory,
        tenant_id=tenant,
        requester_id=user,
        conversation_id=conversation,
        status=ApprovalStatus.PENDING,
    )
    await _add_dispatch(
        factory,
        tenant_id=tenant,
        approval_id=approval_id,
        conversation_id=conversation,
        status=DispatchStatus.PENDING,
    )
    await _purge_chat_tenant(
        factory(), tenant_id=tenant, cutoff=NOW - timedelta(days=1), batch_size=100
    )
    assert await checkpoint_count() == 1
    async with factory() as session:
        await session.execute(
            update(ResumeDispatch)
            .where(ResumeDispatch.conversation_id == conversation)
            .values(status=DispatchStatus.COMPLETED, completed_at=OLD)
        )
        await session.execute(
            update(Approval)
            .where(Approval.id == approval_id)
            .values(status=ApprovalStatus.APPROVED)
        )
        await session.commit()
    await _purge_chat_tenant(
        factory(), tenant_id=tenant, cutoff=NOW - timedelta(days=1), batch_size=100
    )
    assert await checkpoint_count() == 0


@pytest.mark.asyncio
async def test_g22_audit_details_dry_run_changes_nothing(scrub_factory):
    factory = scrub_factory
    tenant, _ = await _seed_base(factory)
    async with factory() as session:
        session.add(
            AuditEvent(
                tenant_id=tenant,
                actor_type="system",
                action="test",
                resource_type="approval",
                resource_id="test",
                description="count only",
                details={"count": 2, "customer_text": SECRET_TEXT},
                category="system",
            )
        )
        await session.commit()
    result = await scrub_audit_details(session_factory=factory, dry_run=True, emit=lambda *_: None)
    assert result["mode"] == "dry-run" and result["rows_changed"] == 0
    assert result["rows_needing_change"] == 1
    async with factory() as session:
        details = (await session.execute(select(AuditEvent.details))).scalar_one()
    assert details["customer_text"] == SECRET_TEXT


@pytest.mark.asyncio
async def test_g22_audit_details_apply_keeps_only_allowlist(scrub_factory, monkeypatch):
    factory = scrub_factory
    tenant, _ = await _seed_base(factory)
    async with factory() as session:
        session.add(
            AuditEvent(
                tenant_id=tenant,
                actor_type="system",
                action="test",
                resource_type="approval",
                resource_id="test",
                description="count only",
                details={"count": 2, "status": "completed", "customer_text": SECRET_TEXT},
                category="system",
            )
        )
        await session.commit()
    monkeypatch.setattr(settings, "AUDIT_DETAILS_SCRUB_ENABLED", True)
    result = await scrub_audit_details(session_factory=factory, dry_run=False, emit=lambda *_: None)
    assert result["rows_changed"] == 1
    async with factory() as session:
        details = (await session.execute(select(AuditEvent.details))).scalar_one()
    assert details == {"count": 2, "status": "completed", "customer_text": REDACTION_MARKER}
    assert SECRET_TEXT not in str(details)
