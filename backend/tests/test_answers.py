"""Tests for the AI answer pipeline and conversation lifecycle.

Note: Vector retrieval tests require PostgreSQL with pgvector extension.
The retrieval-driven tests are automatically skipped when running against SQLite.
"""

from __future__ import annotations

import os
import uuid

import pytest

from app.models.conversation import ConversationStatus
from app.models.message import MessageSenderType
from app.schemas.conversation import ConversationCreate, ConversationUpdate
from app.services.answers import AnswerStatus, answer_message
from app.services.conversations import (
    add_message,
    close_conversation,
    conversation_messages,
    create_conversation,
    get_conversation,
    list_conversations,
    reopen_conversation,
    transfer_conversation,
    update_conversation,
)
from app.services.ingestion import ingest_document
from tests.fakes import (
    BagOfWordsEmbedder,
    FailingChat,
    GroundedChat,
    HallucinatingChat,
)

# Skip the retrieval-driven tests on SQLite (no pgvector support)
_IS_SQLITE = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:").startswith(
    "sqlite"
)
skip_if_sqlite = pytest.mark.skipif(_IS_SQLITE, reason="pgvector feature requires PostgreSQL")


async def _conversation(session, tenant):
    return await create_conversation(
        session,
        tenant_id=tenant.id,
        payload=ConversationCreate(channel="chat", language="ar"),
    )


async def _seed(session, tenant, text="مدة الاسترجاع 14 يومًا."):
    return await ingest_document(
        session,
        tenant_id=tenant.id,
        created_by=None,
        filename="policy.txt",
        data=text.encode("utf-8"),
        embedder=BagOfWordsEmbedder(),
    )


async def _user(session, tenant):
    from app.models import User

    user = User(
        email=f"agent-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Agent",
        password_hash="x",
        tenant_id=tenant.id,
        is_active=True,
    )
    session.add(user)
    await session.commit()
    return user


@pytest.mark.usefixtures("test_roles")
@skip_if_sqlite
class TestAnswerPipeline:
    async def test_answered_with_valid_citations(self, db_session, test_tenant) -> None:
        await _seed(db_session, test_tenant)
        conversation = await _conversation(db_session, test_tenant)

        result = await answer_message(
            db_session,
            conversation=conversation,
            content="ما هي مدة الاسترجاع؟",
            embedder=BagOfWordsEmbedder(),
            chat=GroundedChat(),
        )
        assert result.status is AnswerStatus.ANSWERED, result.reason
        assert result.answer
        assert result.citations
        assert result.ai_message is not None
        assert result.ai_message.sender_type == MessageSenderType.AI
        assert result.ai_message.ai_used is True

        messages = await conversation_messages(db_session, conversation)
        assert [m.sender_type for m in messages] == ["customer", "ai"]

    async def test_no_evidence_escalates(self, db_session, test_tenant) -> None:
        conversation = await _conversation(db_session, test_tenant)
        result = await answer_message(
            db_session,
            conversation=conversation,
            content="ما هي سياسة الاسترجاع؟",
            embedder=BagOfWordsEmbedder(),
            chat=GroundedChat(),
        )
        assert result.status is AnswerStatus.ESCALATED
        assert result.conversation.status == ConversationStatus.ESCALATED.value
        assert result.ai_message is not None
        assert result.ai_message.sender_type == MessageSenderType.SYSTEM

    async def test_missing_provider_is_reported(self, db_session, test_tenant) -> None:
        await _seed(db_session, test_tenant)
        conversation = await _conversation(db_session, test_tenant)
        result = await answer_message(
            db_session,
            conversation=conversation,
            content="ما هي مدة الاسترجاع؟",
            embedder=BagOfWordsEmbedder(),
            chat=None,
        )
        assert result.status is AnswerStatus.PROVIDER_UNAVAILABLE
        assert result.answer is None

    async def test_provider_error_is_reported(self, db_session, test_tenant) -> None:
        await _seed(db_session, test_tenant)
        conversation = await _conversation(db_session, test_tenant)
        result = await answer_message(
            db_session,
            conversation=conversation,
            content="ما هي مدة الاسترجاع؟",
            embedder=BagOfWordsEmbedder(),
            chat=FailingChat(),
        )
        assert result.status is AnswerStatus.PROVIDER_UNAVAILABLE
        assert result.answer is None

    async def test_invented_citation_is_refused(self, db_session, test_tenant) -> None:
        await _seed(db_session, test_tenant)
        conversation = await _conversation(db_session, test_tenant)
        result = await answer_message(
            db_session,
            conversation=conversation,
            content="ما هي مدة الاسترجاع؟",
            embedder=BagOfWordsEmbedder(),
            chat=HallucinatingChat(),
        )
        assert result.status is AnswerStatus.REFUSED
        assert result.answer is None
        assert result.reason == "invalid_citation"
        assert result.conversation.status == ConversationStatus.ESCALATED.value

    async def test_processing_error_is_typed(self, db_session, test_tenant, monkeypatch) -> None:
        await _seed(db_session, test_tenant)
        conversation = await _conversation(db_session, test_tenant)

        async def boom(*args, **kwargs):
            raise RuntimeError("unexpected")

        monkeypatch.setattr("app.services.answers.retrieve", boom)
        result = await answer_message(
            db_session,
            conversation=conversation,
            content="ما هي مدة الاسترجاع؟",
            embedder=BagOfWordsEmbedder(),
            chat=GroundedChat(),
        )
        assert result.status is AnswerStatus.PROCESSING_ERROR
        assert result.reason == "RuntimeError"


@pytest.mark.usefixtures("test_roles")
@skip_if_sqlite
class TestConversationLifecycle:
    async def test_create_list_get(self, db_session, test_tenant) -> None:
        conversation = await _conversation(db_session, test_tenant)
        fetched = await get_conversation(
            db_session, tenant_id=test_tenant.id, conversation_id=conversation.id
        )
        assert fetched is not None
        listed = await list_conversations(db_session, tenant_id=test_tenant.id)
        assert conversation.id in {c.id for c in listed}

    async def test_foreign_conversation_is_invisible(self, db_session, test_tenant) -> None:
        conversation = await _conversation(db_session, test_tenant)
        assert (
            await get_conversation(
                db_session, tenant_id=uuid.uuid4(), conversation_id=conversation.id
            )
            is None
        )

    async def test_update_assigns_agent(self, db_session, test_tenant) -> None:
        conversation = await _conversation(db_session, test_tenant)
        agent = await _user(db_session, test_tenant)
        updated = await update_conversation(
            db_session, conversation, ConversationUpdate(agent_id=agent.id, priority="high")
        )
        assert updated.agent_id == agent.id
        assert updated.priority == "high"

    async def test_close_and_reopen(self, db_session, test_tenant) -> None:
        conversation = await _conversation(db_session, test_tenant)
        closed = await close_conversation(db_session, conversation)
        assert closed.status == ConversationStatus.ENDED.value
        assert closed.ended_at is not None
        reopened = await reopen_conversation(db_session, closed)
        assert reopened.status == ConversationStatus.ACTIVE.value
        assert reopened.ended_at is None

    async def test_transfer(self, db_session, test_tenant) -> None:
        conversation = await _conversation(db_session, test_tenant)
        target = await _user(db_session, test_tenant)
        transferred = await transfer_conversation(
            db_session, conversation, target_user_id=target.id
        )
        assert transferred.status == ConversationStatus.TRANSFERRED.value
        assert transferred.transferred_to == target.id

    async def test_human_message_origin(self, db_session, test_tenant) -> None:
        conversation = await _conversation(db_session, test_tenant)
        message = await add_message(
            db_session,
            conversation,
            sender_type=MessageSenderType.AGENT,
            content="سأساعدك الآن.",
            sender_id=None,
        )
        assert message.sender_type == "agent"
