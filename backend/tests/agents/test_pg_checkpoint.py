"""Real PostgreSQL checkpointer integration tests (P4.2.2-A).

Uses real AsyncPostgresSaver on PostgreSQL for checkpoint persistence, with
sqlite-backed app fixtures for agent/app data. Skips when PostgreSQL is not
reachable.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from langgraph.types import Command
from sqlalchemy import select

import app.services.chat as chat_module
from app.agents.checkpointer import close_checkpoint_manager, create_checkpoint_manager
from app.agents.graph import build_agent_graph, execution_config
from app.models import Approval as ApprovalRow
from app.models import Interaction

from ._helpers import make_context, make_customer, make_user

pytestmark = [pytest.mark.usefixtures("test_roles")]


def _pg_url() -> str | None:
    try:
        from app.core.config import settings

        default = settings.DATABASE_URL
    except Exception:
        default = None
    url = os.environ.get("TEST_POSTGRES_DATABASE_URL") or os.environ.get("DATABASE_URL") or default
    if url and (url.startswith("postgresql://") or url.startswith("postgresql+asyncpg://")):
        return url
    return None


async def _pg_reachable(url: str) -> bool:
    try:
        import asyncpg

        dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
        conn = await asyncpg.connect(dsn, timeout=5)
        await conn.fetchval("select 1")
        await conn.close()
        return True
    except Exception:
        return False


async def _create_manager(url, **kwargs):
    """Prepare checkpoint schema as the owner, then open the saver pool.

    The runtime role has no CREATE privilege (by design); in the
    runtime-role CI job `url` may be the runtime login, whose setup() DDL
    would be denied even though Alembic already created the tables. Run
    setup once as the owner (TEST_POSTGRES_DATABASE_URL /
    TEST_DATABASE_URL) when available, then open with run_setup=False.
    """
    owner_url = os.environ.get("TEST_POSTGRES_DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")
    if owner_url and owner_url != url:
        owner_manager = await create_checkpoint_manager(
            owner_url, min_size=1, max_size=2, run_setup=True
        )
        await close_checkpoint_manager(owner_manager)
        kwargs["run_setup"] = False
    return await create_checkpoint_manager(url, **kwargs)


@pytest_asyncio.fixture
async def pg_checkpointer():
    url = _pg_url()
    if not url or not await _pg_reachable(url):
        pytest.skip("PostgreSQL not available for checkpoint integration tests")
    manager = await _create_manager(url, min_size=1, max_size=2)
    try:
        yield manager
    finally:
        await close_checkpoint_manager(manager)


@pytest.mark.asyncio
async def test_checkpoint_manager_uses_migrated_schema_without_setup():
    """Production path: no DDL privilege, but Alembic already created tables."""
    url = _pg_url()
    if not url or not await _pg_reachable(url):
        pytest.skip("PostgreSQL not available for checkpoint integration tests")
    manager = await create_checkpoint_manager(url, min_size=1, max_size=2, run_setup=False)
    try:
        assert manager.checkpointer is not None
    finally:
        await close_checkpoint_manager(manager)


def _state(conv, actor, tenant, **overrides):
    base = {
        "conversation_id": str(conv.id),
        "tenant_id": str(tenant.id),
        "actor_id": str(actor.id),
        "user_message": "هل ما هي سياسة الاسترجاع لديكم؟",
        "user_language": "ar",
        "turn_count": 0,
        "max_turns": 10,
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_pg_checkpointer_persists_and_resumes_same_thread(
    db_session, test_tenant, pg_checkpointer
):
    actor = await make_user(db_session, test_tenant, ("manager",))
    approver = await make_user(db_session, test_tenant, ("supervisor",))
    customer = await make_customer(db_session, test_tenant)
    from app.models import Conversation

    conv = Conversation(tenant_id=test_tenant.id, channel="chat", language="ar")
    db_session.add(conv)
    await db_session.commit()
    await db_session.refresh(conv)

    state = _state(
        conv,
        actor,
        test_tenant,
        llm_tool_proposal=[
            {"name": "get_customer", "arguments": {"customer_id": str(customer.id)}},
            {
                "name": "create_support_case",
                "arguments": {
                    "customer_id": str(customer.id),
                    "subject": "طلب استرجاع",
                    "description": "أرغب في استرجاع المنتج",
                },
            },
        ],
    )
    ctx = make_context(actor, test_tenant, ("manager",), conv.id, initial_input=state)
    config = execution_config(ctx)
    compiled = build_agent_graph(ctx, session=db_session).compile(
        checkpointer=pg_checkpointer.checkpointer
    )

    with patch.object(chat_module, "OllamaChatClient") as chat_cls:
        chat_cls.return_value.generate = AsyncMock(return_value="تمت المعالجة")
        first = await compiled.ainvoke(state, config=config)

    assert first.get("__interrupt__"), "expected interrupt for write approval"
    snap = await pg_checkpointer.checkpointer.aget_tuple(config)
    assert snap is not None, "checkpoint should persist in PostgreSQL"

    approvals = first.get("pending_approvals") or []
    approval_id = uuid.UUID(approvals[0]["approval_id"])
    row = (
        await db_session.execute(select(ApprovalRow).where(ApprovalRow.id == approval_id))
    ).scalar_one()
    row.status = "approved"
    row.approver_id = approver.id
    row.approved_at = datetime.now(UTC)
    await db_session.commit()

    with patch.object(chat_module, "OllamaChatClient") as chat_cls:
        chat_cls.return_value.generate = AsyncMock(return_value="تم التنفيذ")
        resumed = await compiled.ainvoke(Command(resume={"decision": "approved"}), config=config)

    writes = [
        r for r in (resumed.get("tool_results") or []) if r.get("tool") == "create_support_case"
    ]
    assert len(writes) == 1
    assert writes[0].get("status") == "completed"


@pytest.mark.asyncio
async def test_pg_checkpoint_restart_recovery_new_checkpointer_instance(db_session, test_tenant):
    url = _pg_url()
    if not url or not await _pg_reachable(url):
        pytest.skip("PostgreSQL not available")

    actor = await make_user(db_session, test_tenant, ("manager",))
    approver = await make_user(db_session, test_tenant, ("supervisor",))
    customer = await make_customer(db_session, test_tenant)
    from app.models import Conversation

    conv = Conversation(tenant_id=test_tenant.id, channel="chat", language="ar")
    db_session.add(conv)
    await db_session.commit()
    await db_session.refresh(conv)

    state = _state(
        conv,
        actor,
        test_tenant,
        llm_tool_proposal=[
            {
                "name": "create_support_case",
                "arguments": {
                    "customer_id": str(customer.id),
                    "subject": "طلب استرجاع",
                    "description": "أرغب في استرجاع المنتج",
                },
            }
        ],
    )
    ctx = make_context(actor, test_tenant, ("manager",), conv.id, initial_input=state)
    config = execution_config(ctx)

    manager1 = await _create_manager(url, min_size=1, max_size=2)
    try:
        compiled1 = build_agent_graph(ctx, session=db_session).compile(
            checkpointer=manager1.checkpointer
        )
        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="بانتظار الموافقة")
            first = await compiled1.ainvoke(state, config=config)
        assert first.get("__interrupt__")
        approval_id = uuid.UUID((first.get("pending_approvals") or [])[0]["approval_id"])
    finally:
        await close_checkpoint_manager(manager1)

    manager2 = await _create_manager(url, min_size=1, max_size=2)
    try:
        snap = await manager2.checkpointer.aget_tuple(config)
        assert snap is not None, "checkpoint must survive restart/new checkpointer instance"

        row = (
            await db_session.execute(select(ApprovalRow).where(ApprovalRow.id == approval_id))
        ).scalar_one()
        row.status = "approved"
        row.approver_id = approver.id
        row.approved_at = datetime.now(UTC)
        await db_session.commit()

        compiled2 = build_agent_graph(ctx, session=db_session).compile(
            checkpointer=manager2.checkpointer
        )
        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="تم التنفيذ")
            resumed = await compiled2.ainvoke(
                Command(resume={"decision": "approved"}), config=config
            )

        writes = [
            r for r in (resumed.get("tool_results") or []) if r.get("tool") == "create_support_case"
        ]
        assert len(writes) == 1
        assert writes[0].get("status") == "completed"
        interactions = (
            (
                await db_session.execute(
                    select(Interaction).where(
                        Interaction.tenant_id == test_tenant.id,
                        Interaction.tool_name == "create_support_case",
                        Interaction.status == "completed",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(interactions) == 1
    finally:
        await close_checkpoint_manager(manager2)


@pytest.mark.asyncio
async def test_pg_checkpoint_cross_tenant_resume_rejected(db_session, test_tenant, pg_checkpointer):
    from app.agents.checkpointer import TenantScopedCheckpointSaver
    from app.models import Tenant

    actor = await make_user(db_session, test_tenant, ("manager",))
    customer = await make_customer(db_session, test_tenant)
    from app.models import Conversation

    conv = Conversation(tenant_id=test_tenant.id, channel="chat", language="ar")
    db_session.add(conv)
    await db_session.commit()
    await db_session.refresh(conv)

    state = _state(
        conv,
        actor,
        test_tenant,
        llm_tool_proposal=[
            {
                "name": "create_support_case",
                "arguments": {
                    "customer_id": str(customer.id),
                    "subject": "طلب استرجاع",
                    "description": "تفاصيل الطلب",
                },
            }
        ],
    )
    ctx = make_context(actor, test_tenant, ("manager",), conv.id, initial_input=state)
    config = execution_config(ctx)
    scoped_a = TenantScopedCheckpointSaver(pg_checkpointer.checkpointer, str(test_tenant.id))
    compiled = build_agent_graph(ctx, session=db_session).compile(checkpointer=scoped_a)

    with patch.object(chat_module, "OllamaChatClient") as chat_cls:
        chat_cls.return_value.generate = AsyncMock(return_value="بانتظار")
        first = await compiled.ainvoke(state, config=config)
    assert first.get("__interrupt__")

    other = Tenant(
        name="other-tenant",
        domain=f"ot-{uuid.uuid4().hex[:8]}.example.com",
        email=f"ot-{uuid.uuid4().hex[:8]}@e.com",
        is_active=True,
    )
    db_session.add(other)
    await db_session.commit()
    await db_session.refresh(other)
    scoped_b = TenantScopedCheckpointSaver(pg_checkpointer.checkpointer, str(other.id))
    with pytest.raises(PermissionError):
        await scoped_b.aget_tuple(config)


@pytest.mark.asyncio
async def test_pg_checkpoint_rls_blocks_cross_tenant_db_access():
    """DB-level RLS evidence: non-superuser runtime role cannot read/update/delete
    other tenant checkpoints."""
    url = _pg_url()
    if not url or not await _pg_reachable(url):
        pytest.skip("PostgreSQL not available")
    import asyncpg

    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    tenant_a = str(uuid.uuid4())
    tenant_b = str(uuid.uuid4())
    thread_a = f"agent-{tenant_a}-{uuid.uuid4()}-t0"
    cp_id = str(uuid.uuid4())

    admin = await asyncpg.connect(dsn, timeout=5)
    try:
        await admin.execute("SELECT set_config('app.current_tenant_id', $1, false)", tenant_a)
        await admin.execute(
            """INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id,
            parent_checkpoint_id, type, checkpoint, metadata)
               VALUES ($1, '', $2, NULL, 'json', '{}'::jsonb, '{}'::jsonb)
               ON CONFLICT DO NOTHING""",
            thread_a,
            cp_id,
        )
        await admin.execute(
            """INSERT INTO checkpoint_writes (thread_id, checkpoint_ns, checkpoint_id,
            task_id, idx, channel, type, blob)
               VALUES ($1,'',$2,'task1',0,'messages','json','{}'::bytea) ON CONFLICT DO NOTHING""",
            thread_a,
            cp_id,
        )
        await admin.execute(
            """INSERT INTO checkpoint_blobs (thread_id, checkpoint_ns, channel, version, type, blob)
               VALUES ($1,'','messages','v1','json','{}'::bytea) ON CONFLICT DO NOTHING""",
            thread_a,
        )
    finally:
        await admin.close()

    runtime_dsn = dsn.replace("postgres:pg@", "helix_runtime_test:helix_runtime_test@")
    runtime = await asyncpg.connect(runtime_dsn, timeout=5)
    try:
        await runtime.execute("SELECT set_config('app.current_tenant_id', $1, false)", tenant_b)
        for table in ("checkpoints", "checkpoint_writes", "checkpoint_blobs"):
            rows = await runtime.fetch(
                f"SELECT thread_id FROM {table} WHERE thread_id=$1", thread_a
            )
            assert rows == [], f"runtime role must not read other tenant {table}"
        updated = await runtime.execute(
            "UPDATE checkpoints SET checkpoint='{}'::jsonb WHERE thread_id=$1", thread_a
        )
        assert updated.endswith("0")
        deleted = await runtime.execute(
            "DELETE FROM checkpoint_writes WHERE thread_id=$1", thread_a
        )
        assert deleted.endswith("0")
        deleted = await runtime.execute("DELETE FROM checkpoint_blobs WHERE thread_id=$1", thread_a)
        assert deleted.endswith("0")

        # Missing tenant context fails closed
        await runtime.execute("SELECT set_config('app.current_tenant_id', '', false)")
        rows = await runtime.fetch("SELECT thread_id FROM checkpoints WHERE thread_id=$1", thread_a)
        assert rows == []
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_pg_checkpoint_saver_runtime_role_enforces_rls(
    db_session, test_tenant, pg_checkpointer
):
    """Saver operations under non-superuser runtime role must not read other tenant checkpoints."""
    from app.agents.checkpointer import (
        TenantScopedCheckpointSaver,
        reset_checkpoint_tenant,
        set_checkpoint_tenant,
    )
    from app.models import Conversation, Tenant

    actor = await make_user(db_session, test_tenant, ("manager",))
    customer = await make_customer(db_session, test_tenant)
    conv = Conversation(tenant_id=test_tenant.id, channel="chat", language="ar")
    db_session.add(conv)
    await db_session.commit()
    await db_session.refresh(conv)

    state = _state(
        conv,
        actor,
        test_tenant,
        llm_tool_proposal=[
            {
                "name": "create_support_case",
                "arguments": {
                    "customer_id": str(customer.id),
                    "subject": "طلب استرجاع",
                    "description": "تفاصيل الطلب",
                },
            }
        ],
    )
    ctx = make_context(actor, test_tenant, ("manager",), conv.id, initial_input=state)
    config = execution_config(ctx)
    scoped = TenantScopedCheckpointSaver(pg_checkpointer.checkpointer, str(test_tenant.id))
    compiled = build_agent_graph(ctx, session=db_session).compile(checkpointer=scoped)
    with patch.object(chat_module, "OllamaChatClient") as chat_cls:
        chat_cls.return_value.generate = AsyncMock(return_value="بانتظار")
        await compiled.ainvoke(state, config=config)

    # Runtime role checkpointer: DB RLS should hide tenant A rows when tenant B context is set.
    runtime_url = _pg_url().replace("postgres:pg@", "helix_runtime_test:helix_runtime_test@")
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from app.agents.checkpointer import _configure_checkpoint_connection

    pool = AsyncConnectionPool(
        conninfo=runtime_url.replace("postgresql+asyncpg://", "postgresql://", 1),
        min_size=1,
        max_size=1,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        configure=_configure_checkpoint_connection,
    )
    await pool.open()
    try:
        saver = AsyncPostgresSaver(conn=pool)
        other = Tenant(
            name="other-rt",
            domain=f"ort-{uuid.uuid4().hex[:8]}.example.com",
            email=f"ort-{uuid.uuid4().hex[:8]}@e.com",
            is_active=True,
        )
        db_session.add(other)
        await db_session.commit()
        await db_session.refresh(other)
        tok = set_checkpoint_tenant(str(other.id))
        try:
            assert await saver.aget_tuple(config) is None
        finally:
            reset_checkpoint_tenant(tok)
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_pg_concurrent_approved_execution_single_business_action():
    """Real PG: two concurrent approval executions must produce one business action."""
    import asyncio

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.core.deps import Principal
    from app.models import Customer, Interaction, Role, Tenant, User, UserRole
    from app.models.approval import ApprovalStatus
    from app.services.approvals import (
        ApprovalAlreadyExecutedError,
        execute_approved,
        request_action_approval,
    )

    url = _pg_url()
    if not url or not await _pg_reachable(url):
        pytest.skip("PostgreSQL not available")
    engine = create_async_engine(url, pool_pre_ping=True)
    # This test exercises the P4.2.8 approval-binding schema. Skip when the
    # target DB has not run migration a9b7c3d1e4f2 (e.g. the shared dev DB).
    import asyncpg as _apg

    _chk = await _apg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1), timeout=5)
    try:
        _has_binding = await _chk.fetchval(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name='approvals' AND column_name='conversation_id'"
        )
    finally:
        await _chk.close()
    if not _has_binding:
        pytest.skip("target PostgreSQL DB has not run approval-binding migration")
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with maker() as s:
            tenant = Tenant(
                name="pgconc",
                domain=f"pgc-{uuid.uuid4().hex[:8]}.example.com",
                email=f"pgc-{uuid.uuid4().hex[:8]}@e.com",
                is_active=True,
            )
            s.add(tenant)
            await s.flush()
            manager_role = (
                await s.execute(select(Role).where(Role.name == "manager"))
            ).scalar_one_or_none()
            if manager_role is None:
                manager_role = Role(name="manager", description="test")
                s.add(manager_role)
                await s.flush()
            agent = User(
                email=f"a-{uuid.uuid4().hex[:8]}@e.com",
                full_name="A",
                password_hash="x",
                tenant_id=tenant.id,
                is_active=True,
            )
            manager = User(
                email=f"m-{uuid.uuid4().hex[:8]}@e.com",
                full_name="M",
                password_hash="x",
                tenant_id=tenant.id,
                is_active=True,
            )
            s.add_all([agent, manager])
            await s.flush()
            s.add_all(
                [
                    UserRole(user_id=agent.id, role_id=manager_role.id),
                    UserRole(user_id=manager.id, role_id=manager_role.id),
                ]
            )
            customer = Customer(
                tenant_id=tenant.id, name="C", email=f"c-{uuid.uuid4().hex[:8]}@e.com"
            )
            s.add(customer)
            await s.commit()
            for obj in (tenant, agent, manager, customer):
                await s.refresh(obj)

            approval = await request_action_approval(
                s,
                Principal(user=agent, tenant_id=tenant.id, roles=("manager",)),
                tool_name="create_support_case",
                parameters={
                    "customer_id": str(customer.id),
                    "subject": "concurrent",
                    "description": "details",
                },
                description="d",
            )
            approval.status = ApprovalStatus.APPROVED
            approval.approver_id = manager.id
            approval.approved_at = approval.requested_at
            await s.commit()
            approval_id = approval.id
            tenant_id = tenant.id
            agent_id = agent.id

        async def run_once():
            async with maker() as s2:
                principal = Principal(
                    user=await s2.get(User, agent_id), tenant_id=tenant_id, roles=("manager",)
                )
                try:
                    return await execute_approved(s2, principal, approval_id=approval_id)
                except ApprovalAlreadyExecutedError as e:
                    return e

        r1, r2 = await asyncio.gather(run_once(), run_once())
        results = [r1, r2]
        successes = [r for r in results if not isinstance(r, ApprovalAlreadyExecutedError)]
        failures = [r for r in results if isinstance(r, ApprovalAlreadyExecutedError)]
        assert len(successes) == 1
        assert len(failures) == 1
        async with maker() as s3:
            interactions = (
                (
                    await s3.execute(
                        select(Interaction).where(Interaction.approval_id == approval_id)
                    )
                )
                .scalars()
                .all()
            )
            assert len([i for i in interactions if i.status == "completed"]) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_pg_checkpoint_connection_reuse_no_tenant_leak():
    """A pooled connection reused across tenants must not leak tenant GUC."""
    url = _pg_url()
    if not url or not await _pg_reachable(url):
        pytest.skip("PostgreSQL not available")
    runtime_url = url.replace("postgres:pg@", "helix_runtime_test:helix_runtime_test@")
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from app.agents.checkpointer import (
        _configure_checkpoint_connection,
        reset_checkpoint_tenant,
        set_checkpoint_tenant,
    )

    pool = AsyncConnectionPool(
        conninfo=runtime_url.replace("postgresql+asyncpg://", "postgresql://", 1),
        min_size=1,
        max_size=1,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        configure=_configure_checkpoint_connection,
        check=_configure_checkpoint_connection,
    )
    await pool.open()
    try:
        tenant_a = str(uuid.uuid4())
        tenant_b = str(uuid.uuid4())
        tok = set_checkpoint_tenant(tenant_a)
        try:
            async with pool.connection() as conn:
                cur = await conn.execute("SELECT current_setting('app.current_tenant_id', true)")
                row = await cur.fetchone()
                assert (list(row.values())[0] if isinstance(row, dict) else row[0]) == tenant_a
        finally:
            reset_checkpoint_tenant(tok)
        tok = set_checkpoint_tenant(tenant_b)
        try:
            async with pool.connection() as conn:
                cur = await conn.execute("SELECT current_setting('app.current_tenant_id', true)")
                row = await cur.fetchone()
                assert (list(row.values())[0] if isinstance(row, dict) else row[0]) == tenant_b
        finally:
            reset_checkpoint_tenant(tok)
        # No tenant context => empty/fail-closed
        tok = set_checkpoint_tenant(None)
        try:
            async with pool.connection() as conn:
                cur = await conn.execute("SELECT current_setting('app.current_tenant_id', true)")
                row = await cur.fetchone()
                val = list(row.values())[0] if isinstance(row, dict) else row[0]
                assert val in ("", None)
        finally:
            reset_checkpoint_tenant(tok)
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_pg_checkpoint_rls_guc_spoofable_by_same_role():
    """Threat-model test for tenant-context spoofing under the shared runtime role.

    On a legacy (raw-GUC) database this documents the vulnerability: a spoofed
    GUC reads another tenant's row. On an HMAC-migrated database the same attack
    MUST fail closed. The test detects which design is deployed and asserts the
    correct property, so it is valid in both environments.
    """
    url = _pg_url()
    if not url or not await _pg_reachable(url):
        pytest.skip("PostgreSQL not available")
    import asyncpg

    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    tenant_a = str(uuid.uuid4())
    thread_a = f"agent-{tenant_a}-{uuid.uuid4()}-t0"
    cp_id = str(uuid.uuid4())
    admin = await asyncpg.connect(dsn, timeout=5)
    hmac_active = False
    try:
        secdef = await admin.fetchval(
            """SELECT p.prosecdef FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
               WHERE n.nspname='app' AND p.proname='current_tenant_id'"""
        )
        hmac_active = bool(secdef)
        await admin.execute("SELECT set_config('app.tenant_id', $1, false)", tenant_a)
        await admin.execute(
            """INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id,
            parent_checkpoint_id, type, checkpoint, metadata)
               VALUES ($1, '', $2, NULL, 'json', '{}'::jsonb, '{}'::jsonb)
               ON CONFLICT DO NOTHING""",
            thread_a,
            cp_id,
        )
    finally:
        await admin.close()

    runtime_dsn = dsn.replace("postgres:pg@", "helix_runtime_test:helix_runtime_test@")
    runtime = await asyncpg.connect(runtime_dsn, timeout=5)
    try:
        # Adversarial: runtime role sets the tenant id but has NO valid HMAC token.
        await runtime.execute("SELECT set_config('app.tenant_id', $1, false)", tenant_a)
        await runtime.execute("SELECT set_config('app.tenant_token', $1, false)", "f" * 64)
        await runtime.execute("SELECT set_config('app.current_tenant_id', $1, false)", tenant_a)
        rows = await runtime.fetch("SELECT thread_id FROM checkpoints WHERE thread_id=$1", thread_a)
        if hmac_active:
            assert len(rows) == 0, "HMAC boundary must block forged tenant context"
        else:
            assert len(rows) == 1, "legacy raw-GUC design is spoofable (documented vulnerability)"
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_pg_two_graph_instances_resume_same_execution_once(db_session, test_tenant):
    """Two graph instances resume the same paused execution concurrently.

    Acceptance: at most one approved business action is persisted; the other
    attempt observes the already-executed outcome.
    """
    import asyncio
    from datetime import UTC, datetime

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    url = _pg_url()
    if not url or not await _pg_reachable(url):
        pytest.skip("PostgreSQL not available")
    # Graph now binds approvals to conversation/thread (migration a9b7c3d1e4f2).
    import asyncpg as _apg

    _c = await _apg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1), timeout=5)
    try:
        _ok = await _c.fetchval(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name='approvals' AND column_name='conversation_id'"
        )
    finally:
        await _c.close()
    if not _ok:
        pytest.skip("approval-binding migration not applied")

    actor = await make_user(db_session, test_tenant, ("manager",))
    approver = await make_user(db_session, test_tenant, ("supervisor",))
    customer = await make_customer(db_session, test_tenant)
    from app.models import Conversation

    conv = Conversation(tenant_id=test_tenant.id, channel="chat", language="ar")
    db_session.add(conv)
    await db_session.commit()
    await db_session.refresh(conv)

    state = _state(
        conv,
        actor,
        test_tenant,
        llm_tool_proposal=[
            {
                "name": "create_support_case",
                "arguments": {
                    "customer_id": str(customer.id),
                    "subject": "طلب",
                    "description": "تفاصيل الطلب",
                },
            }
        ],
    )
    ctx = make_context(actor, test_tenant, ("manager",), conv.id, initial_input=state)
    config = execution_config(ctx)

    manager = await _create_manager(url, min_size=2, max_size=4)
    try:
        compiled = build_agent_graph(ctx, session=db_session).compile(
            checkpointer=manager.checkpointer
        )
        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="بانتظار")
            first = await compiled.ainvoke(state, config=config)
        assert first.get("__interrupt__")
        approval_id = uuid.UUID((first.get("pending_approvals") or [])[0]["approval_id"])

        row = (
            await db_session.execute(select(ApprovalRow).where(ApprovalRow.id == approval_id))
        ).scalar_one()
        row.status = "approved"
        row.approver_id = approver.id
        row.approved_at = datetime.now(UTC)
        await db_session.commit()

        maker = async_sessionmaker(db_session.bind, class_=AsyncSession, expire_on_commit=False)

        async def resume_once():
            async with maker() as s:
                c = build_agent_graph(ctx, session=s).compile(checkpointer=manager.checkpointer)
                return await c.ainvoke(Command(resume={"decision": "approved"}), config=config)

        # Patch ONCE around the concurrent resumes. Nesting patch.object inside
        # both coroutines is unsafe: their overlapping __exit__ calls can
        # restore a stale MagicMock into the shared module global.
        with patch.object(chat_module, "OllamaChatClient") as chat_cls:
            chat_cls.return_value.generate = AsyncMock(return_value="تم")
            await asyncio.gather(resume_once(), resume_once(), return_exceptions=True)
    finally:
        await close_checkpoint_manager(manager)

    # Regression guard: concurrent resumes must not leave a stale mock in the
    # shared chat module global (this contaminated later real-provider tests).
    import inspect as _inspect

    assert _inspect.isclass(chat_module.OllamaChatClient)

    interactions = (
        (
            await db_session.execute(
                select(Interaction).where(
                    Interaction.approval_id == approval_id, Interaction.status == "completed"
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(interactions) == 1
