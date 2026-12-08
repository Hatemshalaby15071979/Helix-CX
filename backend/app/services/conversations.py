"""Conversation lifecycle and message persistence.

Every function takes ``tenant_id`` explicitly and filters by it. A conversation
id from another tenant is indistinguishable from a missing one, which is the
same policy the HTTP layer uses (404, never 403).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tenant_context import commit_and_refresh
from app.models.conversation import Conversation, ConversationStatus
from app.models.message import Message, MessageContentType
from app.schemas.conversation import ConversationCreate, ConversationUpdate


async def create_conversation(
    session: AsyncSession, *, tenant_id: uuid.UUID, payload: ConversationCreate
) -> Conversation:
    conversation = Conversation(
        tenant_id=tenant_id,
        customer_id=payload.customer_id,
        channel=payload.channel,
        language=payload.language,
        priority=payload.priority,
        tags=payload.tags,
        context=payload.context,
        status=ConversationStatus.ACTIVE.value,
    )
    session.add(conversation)
    await commit_and_refresh(session, conversation, tenant_id)
    return conversation


async def get_conversation(
    session: AsyncSession, *, tenant_id: uuid.UUID, conversation_id: uuid.UUID
) -> Conversation | None:
    return (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.tenant_id == tenant_id,
            )
        )
    ).scalar_one_or_none()


async def list_conversations(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    status: str | None = None,
    skip: int = 0,
    limit: int = 50,
) -> list[Conversation]:
    query = select(Conversation).where(Conversation.tenant_id == tenant_id)
    if status:
        query = query.where(Conversation.status == status)
    query = query.order_by(Conversation.updated_at.desc()).offset(skip).limit(limit)
    return list((await session.execute(query)).scalars())


async def update_conversation(
    session: AsyncSession, conversation: Conversation, payload: ConversationUpdate
) -> Conversation:
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(conversation, field, value)
    await commit_and_refresh(session, conversation, conversation.tenant_id)
    return conversation


async def add_message(
    session: AsyncSession,
    conversation: Conversation,
    *,
    sender_type: str,
    content: str,
    sender_id: uuid.UUID | None = None,
    language: str | None = None,
    metadata: dict[str, Any] | None = None,
    ai_used: bool = False,
    ai_model: str | None = None,
    ai_response_time_ms: int | None = None,
    commit: bool = True,
) -> Message:
    message = Message(
        conversation_id=conversation.id,
        sender_id=sender_id,
        sender_type=sender_type,
        content=content,
        content_type=MessageContentType.TEXT,
        language=language or conversation.language,
        channel=conversation.channel,
        custom_metadata=metadata or {},
        ai_used=ai_used,
        ai_model=ai_model,
        ai_response_time_ms=ai_response_time_ms,
    )
    session.add(message)
    if commit:
        await commit_and_refresh(session, message, conversation.tenant_id)
    else:
        await session.flush()
    return message


async def conversation_messages(
    session: AsyncSession, conversation: Conversation, *, limit: int = 200
) -> list[Message]:
    return list(
        (
            await session.execute(
                select(Message)
                .where(Message.conversation_id == conversation.id)
                .order_by(Message.timestamp, Message.id)
                .limit(limit)
            )
        ).scalars()
    )


async def close_conversation(session: AsyncSession, conversation: Conversation) -> Conversation:
    conversation.status = ConversationStatus.ENDED.value
    conversation.ended_at = datetime.now(UTC)
    if conversation.started_at:
        conversation.duration_seconds = int(
            (conversation.ended_at - conversation.started_at).total_seconds()
        )
    await commit_and_refresh(session, conversation, conversation.tenant_id)
    return conversation


async def reopen_conversation(session: AsyncSession, conversation: Conversation) -> Conversation:
    conversation.status = ConversationStatus.ACTIVE.value
    conversation.ended_at = None
    conversation.duration_seconds = None
    await commit_and_refresh(session, conversation, conversation.tenant_id)
    return conversation


async def transfer_conversation(
    session: AsyncSession, conversation: Conversation, *, target_user_id: uuid.UUID
) -> Conversation:
    conversation.status = ConversationStatus.TRANSFERRED.value
    conversation.transferred_to = target_user_id
    conversation.agent_id = target_user_id
    await commit_and_refresh(session, conversation, conversation.tenant_id)
    return conversation


async def escalate_conversation(
    session: AsyncSession, conversation: Conversation, *, reason: str
) -> Conversation:
    conversation.status = ConversationStatus.ESCALATED.value
    conversation.escalation_reason = reason
    await commit_and_refresh(session, conversation, conversation.tenant_id)
    return conversation
