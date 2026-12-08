"""R14-B/N20a: a failed request must leave no rows behind.

Before the fix, ``create_conversation`` did ``commit()`` then ``refresh()``;
when the refresh failed (under `helix_runtime` the post-commit transaction
has no tenant context, so the row is invisible) the request returned HTTP
500 **with the row already persisted**. The service now flushes, refreshes
and commits in that order and rolls back on any failure. This test forces
the failure *after* the first write (at refresh time) and asserts nothing
persisted — on any engine.
"""

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Conversation
from app.schemas.conversation import ConversationCreate
from app.services.conversations import create_conversation


@pytest.mark.asyncio
async def test_create_conversation_failure_after_write_leaves_no_row(
    db_session: AsyncSession, test_tenant, monkeypatch
):
    real_refresh = AsyncSession.refresh

    async def failing_refresh(self, instance, *args, **kwargs):
        if isinstance(instance, Conversation):
            raise RuntimeError("forced failure after the write, before commit")
        return await real_refresh(self, instance, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "refresh", failing_refresh)

    tenant_id = test_tenant.id  # capture before rollback expires fixtures
    with pytest.raises(RuntimeError, match="forced failure"):
        await create_conversation(
            db_session,
            tenant_id=tenant_id,
            payload=ConversationCreate(channel="chat"),
        )

    monkeypatch.setattr(AsyncSession, "refresh", real_refresh)
    count = (
        await db_session.execute(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.tenant_id == tenant_id)
        )
    ).scalar()
    assert count == 0, "failed create_conversation left a persisted row behind"


@pytest.mark.asyncio
async def test_create_conversation_success_persists(db_session: AsyncSession, test_tenant):
    conversation = await create_conversation(
        db_session,
        tenant_id=test_tenant.id,
        payload=ConversationCreate(channel="chat"),
    )
    assert conversation.id is not None
    found = (
        await db_session.execute(select(Conversation).where(Conversation.id == conversation.id))
    ).scalar_one_or_none()
    assert found is not None
    assert found.tenant_id == test_tenant.id
    _ = uuid  # keep linters quiet if fixtures change shape
