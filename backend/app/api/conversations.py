"""Conversation and AI-answer endpoints.

Every route resolves the conversation through the caller's tenant; a foreign id
returns 404. The AI endpoint returns a typed status, never a fabricated answer:
``provider_unavailable`` and ``processing_error`` are first-class responses.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.knowledge import get_embedder
from app.core.deps import Principal, require
from app.core.permissions import Permission
from app.db import get_session
from app.models.conversation import Conversation
from app.schemas.conversation import (
    AnswerRead,
    ConversationCreate,
    ConversationRead,
    ConversationUpdate,
    MessageCreate,
    MessageRead,
    TransferRequest,
)
from app.services.answers import AnswerResult, answer_message, citations_from_result
from app.services.chat import ChatClient, get_chat_client
from app.services.conversations import (
    add_message,
    close_conversation,
    conversation_messages,
    create_conversation,
    escalate_conversation,
    get_conversation,
    list_conversations,
    reopen_conversation,
    transfer_conversation,
    update_conversation,
)
from app.services.ingestion import EmbeddingProvider

conversations_router = APIRouter(prefix="/conversations")

_NOT_FOUND = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")


def get_chat() -> ChatClient | None:
    """Dependency seam so tests can inject a deterministic chat client."""
    return get_chat_client()


async def _owned(
    session: AsyncSession, conversation_id: uuid.UUID, principal: Principal
) -> Conversation:
    conversation = await get_conversation(
        session, tenant_id=principal.tenant_id, conversation_id=conversation_id
    )
    if conversation is None:
        raise _NOT_FOUND
    return conversation


def _answer_read(result: AnswerResult) -> AnswerRead:
    return AnswerRead(
        status=result.status.value,
        answer=result.answer,
        reason=result.reason,
        conversation_id=result.conversation.id,
        user_message_id=result.user_message.id,
        ai_message_id=result.ai_message.id if result.ai_message else None,
        citations=citations_from_result(result),
        latency_ms=result.latency_ms,
    )


@conversations_router.post("", response_model=ConversationRead, status_code=status.HTTP_201_CREATED)
async def start_conversation(
    payload: ConversationCreate,
    principal: Principal = Depends(require(Permission.CONVERSATION_WRITE)),
    session: AsyncSession = Depends(get_session),
) -> Conversation:
    return await create_conversation(session, tenant_id=principal.tenant_id, payload=payload)


@conversations_router.get("", response_model=list[ConversationRead])
async def index_conversations(
    status_filter: str | None = Query(None, alias="status", max_length=20),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    principal: Principal = Depends(require(Permission.CONVERSATION_READ)),
    session: AsyncSession = Depends(get_session),
) -> list[Conversation]:
    return await list_conversations(
        session,
        tenant_id=principal.tenant_id,
        status=status_filter,
        skip=skip,
        limit=limit,
    )


@conversations_router.get("/{conversation_id}", response_model=ConversationRead)
async def show_conversation(
    conversation_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CONVERSATION_READ)),
    session: AsyncSession = Depends(get_session),
) -> Conversation:
    return await _owned(session, conversation_id, principal)


@conversations_router.patch("/{conversation_id}", response_model=ConversationRead)
async def edit_conversation(
    conversation_id: uuid.UUID,
    payload: ConversationUpdate,
    principal: Principal = Depends(require(Permission.CONVERSATION_WRITE)),
    session: AsyncSession = Depends(get_session),
) -> Conversation:
    conversation = await _owned(session, conversation_id, principal)
    return await update_conversation(session, conversation, payload)


@conversations_router.get("/{conversation_id}/messages", response_model=list[MessageRead])
async def list_messages(
    conversation_id: uuid.UUID,
    limit: int = Query(200, ge=1, le=1000),
    principal: Principal = Depends(require(Permission.CONVERSATION_READ)),
    session: AsyncSession = Depends(get_session),
):
    conversation = await _owned(session, conversation_id, principal)
    return await conversation_messages(session, conversation, limit=limit)


@conversations_router.post(
    "/{conversation_id}/messages",
    response_model=MessageRead,
    status_code=status.HTTP_201_CREATED,
)
async def post_human_message(
    conversation_id: uuid.UUID,
    payload: MessageCreate,
    principal: Principal = Depends(require(Permission.CONVERSATION_WRITE)),
    session: AsyncSession = Depends(get_session),
):
    conversation = await _owned(session, conversation_id, principal)
    return await add_message(
        session,
        conversation,
        sender_type=payload.sender_type,
        content=payload.content,
        sender_id=principal.user_id,
    )


@conversations_router.post("/{conversation_id}/answer", response_model=AnswerRead)
async def answer(
    conversation_id: uuid.UUID,
    payload: MessageCreate,
    principal: Principal = Depends(require(Permission.CONVERSATION_WRITE)),
    session: AsyncSession = Depends(get_session),
    embedder: EmbeddingProvider = Depends(get_embedder),
    chat: ChatClient | None = Depends(get_chat),
) -> AnswerRead:
    """Store the inbound message and run the grounded-answer pipeline."""
    conversation = await _owned(session, conversation_id, principal)
    result = await answer_message(
        session,
        conversation=conversation,
        content=payload.content,
        embedder=embedder,
        chat=chat,
        sender_id=principal.user_id,
        sender_type=payload.sender_type,
    )
    return _answer_read(result)


@conversations_router.post("/{conversation_id}/close", response_model=ConversationRead)
async def close(
    conversation_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CONVERSATION_WRITE)),
    session: AsyncSession = Depends(get_session),
) -> Conversation:
    conversation = await _owned(session, conversation_id, principal)
    return await close_conversation(session, conversation)


@conversations_router.post("/{conversation_id}/reopen", response_model=ConversationRead)
async def reopen(
    conversation_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CONVERSATION_WRITE)),
    session: AsyncSession = Depends(get_session),
) -> Conversation:
    conversation = await _owned(session, conversation_id, principal)
    return await reopen_conversation(session, conversation)


@conversations_router.post("/{conversation_id}/transfer", response_model=ConversationRead)
async def transfer(
    conversation_id: uuid.UUID,
    payload: TransferRequest,
    principal: Principal = Depends(require(Permission.CONVERSATION_WRITE)),
    session: AsyncSession = Depends(get_session),
) -> Conversation:
    conversation = await _owned(session, conversation_id, principal)
    return await transfer_conversation(session, conversation, target_user_id=payload.target_user_id)


@conversations_router.post("/{conversation_id}/escalate", response_model=ConversationRead)
async def escalate(
    conversation_id: uuid.UUID,
    reason: str = Query(..., min_length=1, max_length=500),
    principal: Principal = Depends(require(Permission.CONVERSATION_ESCALATE)),
    session: AsyncSession = Depends(get_session),
) -> Conversation:
    conversation = await _owned(session, conversation_id, principal)
    return await escalate_conversation(session, conversation, reason=reason)
