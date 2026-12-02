"""Phase 10 real-PG verification of resume-dispatch tenant RLS."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

PG_URL = os.environ.get("TEST_POSTGRES_DATABASE_URL", "")
BACKEND_DIR = Path(__file__).resolve().parents[1]


def _expected_alembic_head() -> str:
    """Single scripted head; keeps this check in step with new migrations."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    heads = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini"))).get_heads()
    assert len(heads) == 1, heads
    return heads[0]


@pytest.mark.asyncio
async def test_dispatch_rls_blocks_cross_tenant_read_write():
    if not PG_URL.startswith("postgresql"):
        pytest.skip("isolated PostgreSQL required")
    import importlib

    import asyncpg
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.db import Base

    importlib.import_module("app.models")
    from app.models import Approval, Tenant, User

    dsn = PG_URL.replace("postgresql+asyncpg://", "postgresql://", 1)
    engine = create_async_engine(PG_URL, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    ta, tb = str(uuid.uuid4()), str(uuid.uuid4())
    dispatch_id = str(uuid.uuid4())
    async with maker() as session:
        for tid in (ta, tb):
            session.add(Tenant(id=uuid.UUID(tid), name=f"t-{tid[:6]}", domain=f"{tid[:8]}.example"))
        await session.flush()
        user = User(
            tenant_id=uuid.UUID(ta),
            email=f"rls-{uuid.uuid4().hex[:8]}@e.com",
            full_name="RLS",
            password_hash="x",
            is_active=True,
            is_verified=True,
        )
        session.add(user)
        await session.flush()
        approval = Approval(
            tenant_id=uuid.UUID(ta),
            requester_id=user.id,
            action_type="tool_use",
            action_description="rls",
            action_details={},
            tool_parameters={},
            status="approved",
            priority="normal",
        )
        session.add(approval)
        await session.flush()
        approval_id = str(approval.id)
        await session.commit()
    admin = await asyncpg.connect(dsn, timeout=5)
    try:
        await admin.execute(
            """INSERT INTO resume_dispatches(id,tenant_id,approval_id,conversation_id,turn_index,
                   execution_thread,idempotency_key,status,attempts,next_attempt_at,created_at,updated_at)
               VALUES($1,$2,$3,$4,0,'t',$5,'pending',0,now(),now(),now())
               ON CONFLICT DO NOTHING""",
            dispatch_id,
            ta,
            approval_id,
            str(uuid.uuid4()),
            f"key-{dispatch_id}",
        )
    finally:
        await admin.close()

    runtime_dsn = dsn.replace("postgres:pg@", "helix_runtime_test:helix_runtime_test@")
    runtime = await asyncpg.connect(runtime_dsn, timeout=5)
    try:
        from app.db.tenant_hmac import mint_tenant_token

        await runtime.execute("SELECT set_config('app.tenant_id',$1,false)", tb)
        await runtime.execute(
            "SELECT set_config('app.tenant_token',$1,false)", mint_tenant_token(tb)
        )
        assert (
            await runtime.fetchval(
                "SELECT count(*) FROM resume_dispatches WHERE id=$1", dispatch_id
            )
            == 0
        )
        updated = await runtime.execute(
            "UPDATE resume_dispatches SET status='completed' WHERE id=$1", dispatch_id
        )
        assert updated.endswith("0")
        deleted = await runtime.execute("DELETE FROM resume_dispatches WHERE id=$1", dispatch_id)
        assert deleted.endswith("0")
        # Missing context also fails closed.
        await runtime.execute("SELECT set_config('app.tenant_id','',false)")
        await runtime.execute("SELECT set_config('app.tenant_token','',false)")
        assert (
            await runtime.fetchval(
                "SELECT count(*) FROM resume_dispatches WHERE id=$1", dispatch_id
            )
            == 0
        )
        # Correct tenant can read (proves policy is not simply denying everything).
        await runtime.execute("SELECT set_config('app.tenant_id',$1,false)", ta)
        await runtime.execute(
            "SELECT set_config('app.tenant_token',$1,false)", mint_tenant_token(ta)
        )
        assert (
            await runtime.fetchval(
                "SELECT count(*) FROM resume_dispatches WHERE id=$1", dispatch_id
            )
            == 1
        )
    finally:
        await runtime.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_migration_head_and_policy_present():
    if not PG_URL.startswith("postgresql"):
        pytest.skip("isolated PostgreSQL required")
    import asyncpg

    conn = await asyncpg.connect(
        PG_URL.replace("postgresql+asyncpg://", "postgresql://", 1), timeout=5
    )
    try:
        version = await conn.fetchval("SELECT version_num FROM alembic_version")
        assert version == _expected_alembic_head(), version
        policy = await conn.fetchval(
            "SELECT policyname FROM pg_policies WHERE tablename='resume_dispatches'"
        )
        assert policy == "tenant_isolation_resume_dispatches"
        grants = await conn.fetch(
            "SELECT grantee, privilege_type FROM information_schema.role_table_grants "
            "WHERE table_name='resume_dispatches'"
        )
        assert any(
            g["grantee"] == "helix_runtime_test" and g["privilege_type"] == "SELECT" for g in grants
        )
    finally:
        await conn.close()
