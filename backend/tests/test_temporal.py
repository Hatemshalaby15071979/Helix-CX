"""Temporal acceptance tests for policy versioning (F-036).

Each test drives the real ingestion and retrieval services against PostgreSQL:
a document is uploaded, published, superseded or given an effective window, and
then queried through the same code path the answer pipeline uses.

Note: The retrieval-driven tests (supersession query checks, effective windows,
conflicting current policies, and the version change during a conversation)
exercise the pgvector-backed ``retrieve()`` / ``answer_message()`` path and
require PostgreSQL. They are automatically skipped when running against
SQLite. Pure-classification tests and ingestion-only tests still run on
SQLite.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models.document import Document, DocumentStatus
from app.schemas.conversation import ConversationCreate
from app.services.answerability import EvidenceOutcome, assess_answerability
from app.services.answers import AnswerStatus, answer_message
from app.services.conversations import create_conversation
from app.services.ingestion import ingest_document
from app.services.retrieval import RetrievalFilters, RetrievalResult, RetrievedChunk, retrieve
from app.services.temporal import TemporalState, state_of
from tests.fakes import BagOfWordsEmbedder, GroundedChat

# Skip the retrieval-driven tests on SQLite (no pgvector support)
_IS_SQLITE = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:").startswith(
    "sqlite"
)
skip_if_sqlite = pytest.mark.skipif(_IS_SQLITE, reason="pgvector feature requires PostgreSQL")

_QUERY = "ما هي مدة الاسترجاع؟"
_OLD_TEXT = "مدة الاسترجاع 14 يوم."
_NEW_TEXT = "مدة الاسترجاع 30 يوم."


async def _ingest(session, tenant, text: str, *, name: str = "policy.txt", **kwargs):
    outcome = await ingest_document(
        session,
        tenant_id=tenant.id,
        created_by=None,
        filename=name,
        data=text.encode("utf-8"),
        embedder=BagOfWordsEmbedder(),
        **kwargs,
    )
    assert outcome.document.ingestion_status == "published", outcome.error
    return outcome.document


async def _set_window(session, document: Document, start, end) -> None:
    document.effective_from = start
    document.effective_to = end
    await session.commit()


async def _retrieve(session, tenant, *, as_of: datetime | None = None):
    return await retrieve(
        session,
        tenant_id=tenant.id,
        query=_QUERY,
        embedder=BagOfWordsEmbedder(),
        top_k=5,
        filters=RetrievalFilters(as_of=as_of),
    )


class TestTemporalClassification:
    def test_states(self) -> None:
        now = datetime(2026, 6, 1, tzinfo=UTC)
        common = {"status": DocumentStatus.PUBLISHED.value, "superseded_by_id": None}
        assert (
            state_of(
                **common,
                effective_from=now - timedelta(days=1),
                effective_to=None,
                now=now,
            )
            is TemporalState.CURRENT
        )
        assert (
            state_of(
                **common,
                effective_from=now + timedelta(days=1),
                effective_to=None,
                now=now,
            )
            is TemporalState.SCHEDULED
        )
        assert (
            state_of(
                **common,
                effective_from=now - timedelta(days=10),
                effective_to=now - timedelta(days=1),
                now=now,
            )
            is TemporalState.EXPIRED
        )
        assert (
            state_of(
                status=DocumentStatus.PUBLISHED.value,
                effective_from=now - timedelta(days=1),
                effective_to=None,
                superseded_by_id="00000000-0000-0000-0000-000000000001",
                now=now,
            )
            is TemporalState.SUPERSEDED
        )
        assert (
            state_of(**common, effective_from=None, effective_to=None, now=now)
            is TemporalState.UNKNOWN
        )

    def test_naive_timestamp_is_read_as_utc(self) -> None:
        """A naive timestamp must not be interpreted in the host's timezone."""
        now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
        naive = datetime(2026, 6, 1, 11, 0)
        assert (
            state_of(
                status=DocumentStatus.PUBLISHED.value,
                effective_from=naive,
                effective_to=None,
                superseded_by_id=None,
                now=now,
            )
            is TemporalState.CURRENT
        )


@pytest.mark.usefixtures("test_roles")
@skip_if_sqlite
class TestSupersession:
    async def test_new_version_closes_the_old_one(self, db_session, test_tenant) -> None:
        old = await _ingest(db_session, test_tenant, _OLD_TEXT)
        new = await _ingest(
            db_session, test_tenant, _NEW_TEXT, name="policy-v2.txt", supersedes_id=old.id
        )

        await db_session.refresh(old)
        assert old.status == DocumentStatus.ARCHIVED.value
        assert old.superseded_by_id == new.id
        assert old.effective_to is not None
        assert new.previous_version_id == old.id
        assert new.version == old.version + 1

    async def test_current_query_returns_only_the_new_version(
        self, db_session, test_tenant
    ) -> None:
        old = await _ingest(db_session, test_tenant, _OLD_TEXT)
        new = await _ingest(
            db_session, test_tenant, _NEW_TEXT, name="policy-v2.txt", supersedes_id=old.id
        )

        result = await _retrieve(db_session, test_tenant)
        document_ids = {chunk.document_id for chunk in result.chunks}
        assert document_ids == {new.id}
        assert old.id not in document_ids

    async def test_same_policy_uploaded_twice_leaves_one_current_version(
        self, db_session, test_tenant
    ) -> None:
        old = await _ingest(db_session, test_tenant, _OLD_TEXT)
        new = await _ingest(
            db_session, test_tenant, _OLD_TEXT, name="policy-copy.txt", supersedes_id=old.id
        )

        rows = (
            (await db_session.execute(select(Document).where(Document.tenant_id == test_tenant.id)))
            .scalars()
            .all()
        )
        current = [row for row in rows if row.status == DocumentStatus.PUBLISHED.value]
        assert [row.id for row in current] == [new.id]
        assert len(rows) == 2


@skip_if_sqlite
class TestEffectiveWindows:
    async def test_future_effective_replacement_is_not_current(
        self, db_session, test_tenant
    ) -> None:
        old = await _ingest(db_session, test_tenant, _OLD_TEXT)
        new = await _ingest(
            db_session, test_tenant, _NEW_TEXT, name="policy-v2.txt", supersedes_id=old.id
        )
        future = datetime.now(UTC) + timedelta(days=30)
        await _set_window(db_session, new, future, None)

        # Now: the old version is archived and the new one is scheduled, so
        # nothing is current. That is the correct answer rather than citing
        # either of them.
        current = await _retrieve(db_session, test_tenant)
        assert current.chunks == []

        # After the switch-over date, only the replacement is effective.
        later = await _retrieve(db_session, test_tenant, as_of=future + timedelta(days=1))
        assert {chunk.document_id for chunk in later.chunks} == {new.id}

    async def test_expired_policy_is_excluded_from_current_retrieval(
        self, db_session, test_tenant
    ) -> None:
        document = await _ingest(db_session, test_tenant, _OLD_TEXT)
        await _set_window(
            db_session,
            document,
            datetime.now(UTC) - timedelta(days=30),
            datetime.now(UTC) - timedelta(days=1),
        )

        assert (await _retrieve(db_session, test_tenant)).chunks == []

        before_expiry = await _retrieve(
            db_session,
            test_tenant,
            as_of=datetime.now(UTC) - timedelta(days=2),
        )
        assert {chunk.document_id for chunk in before_expiry.chunks} == {document.id}

    async def test_historical_question_returns_the_version_in_force(
        self, db_session, test_tenant
    ) -> None:
        old = await _ingest(db_session, test_tenant, _OLD_TEXT)
        new = await _ingest(
            db_session, test_tenant, _NEW_TEXT, name="policy-v2.txt", supersedes_id=old.id
        )
        await _set_window(
            db_session, old, datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 3, 1, tzinfo=UTC)
        )
        await _set_window(db_session, new, datetime(2026, 3, 1, tzinfo=UTC), None)

        historical = await _retrieve(
            db_session, test_tenant, as_of=datetime(2026, 2, 1, tzinfo=UTC)
        )
        assert {chunk.document_id for chunk in historical.chunks} == {old.id}

        current = await _retrieve(db_session, test_tenant)
        assert {chunk.document_id for chunk in current.chunks} == {new.id}

    async def test_missing_effective_date_cannot_be_cited(self, db_session, test_tenant) -> None:
        document = await _ingest(db_session, test_tenant, _OLD_TEXT)
        await _set_window(db_session, document, None, None)

        # Retrieval excludes it; if a stale result reaches the gate anyway, the
        # gate reports that validity cannot be established.
        assert (await _retrieve(db_session, test_tenant)).chunks == []

        chunk = RetrievedChunk(
            chunk_id=document.id,
            document_id=document.id,
            document_title="policy",
            document_version=1,
            chunk_index=0,
            text=_OLD_TEXT,
            source_location=None,
            page_number=None,
            score=0.9,
            vector_score=0.9,
            lexical_score=0.0,
            effective_from=None,
        )
        decision = assess_answerability(
            RetrievalResult(query=_QUERY, normalized_query=_QUERY, chunks=[chunk])
        )
        assert decision.outcome is EvidenceOutcome.INVALID_SOURCE
        assert decision.reason == "validity_unknown"


@skip_if_sqlite
class TestConflictingCurrentPolicies:
    async def test_two_active_policies_with_different_values_escalate(
        self, db_session, test_tenant
    ) -> None:
        await _ingest(db_session, test_tenant, _OLD_TEXT, name="policy-a.txt")
        await _ingest(db_session, test_tenant, _NEW_TEXT, name="policy-b.txt")

        result = await _retrieve(db_session, test_tenant)
        assert len({chunk.document_id for chunk in result.chunks}) == 2

        decision = assess_answerability(result)
        assert decision.outcome is EvidenceOutcome.CONTRADICTORY
        assert decision.signals.contradiction is not None


@skip_if_sqlite
class TestVersionChangeDuringConversation:
    async def test_second_answer_uses_the_new_version(self, db_session, test_tenant) -> None:
        old = await _ingest(db_session, test_tenant, _OLD_TEXT)
        conversation = await create_conversation(
            db_session,
            tenant_id=test_tenant.id,
            payload=ConversationCreate(channel="chat", language="ar"),
        )

        first = await answer_message(
            db_session,
            conversation=conversation,
            content=_QUERY,
            embedder=BagOfWordsEmbedder(),
            chat=GroundedChat(),
        )
        assert first.status is AnswerStatus.ANSWERED, first.reason
        assert {citation.document_id for citation in first.citations} == {old.id}

        new = await _ingest(
            db_session, test_tenant, _NEW_TEXT, name="policy-v2.txt", supersedes_id=old.id
        )

        second = await answer_message(
            db_session,
            conversation=conversation,
            content=_QUERY,
            embedder=BagOfWordsEmbedder(),
            chat=GroundedChat(),
        )
        assert second.status is AnswerStatus.ANSWERED, second.reason
        assert {citation.document_id for citation in second.citations} == {new.id}
        assert all(citation.document_version == 2 for citation in second.citations)
        assert all(citation.effective_from is not None for citation in second.citations)
