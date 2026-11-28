"""The AI response pipeline.

Order of operations, each of which can stop the pipeline with a typed outcome:

1. persist the customer message;
2. detect the language;
3. retrieve evidence for the tenant;
4. decide whether the evidence is sufficient;
5. generate an answer from evidence only;
6. extract and validate the cited chunk ids;
7. persist the answer or escalate/refuse;
8. write an audit event.

A provider outage is ``PROVIDER_UNAVAILABLE``. An unexpected exception is
``PROCESSING_ERROR``. Neither is ever returned as a successful answer.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Conversation
from app.models.message import Message, MessageSenderType
from app.services.answerability import (
    AnswerabilityDecision,
    EvidenceOutcome,
    assess_answerability,
)
from app.services.arabic import detect_language
from app.services.audit import record_event
from app.services.chat import (
    SYSTEM_PROMPT,
    ChatClient,
    ChatError,
    build_grounded_prompt,
)
from app.services.citations import (
    Citation,
    CitationRef,
    validate_citations,
)
from app.services.conversations import add_message, escalate_conversation
from app.services.retrieval import RetrievalResult, retrieve

_CHUNK_ID = re.compile(
    r"\[([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]"
)
_ESCALATION_MESSAGE = "تم تحويل محادثتك إلى أحد موظفي خدمة العملاء."
_REFUSAL_MESSAGE = "تعذر التحقق من المصادر، لذا لن أخمّن. تم تحويل المحادثة إلى موظف."
_CLARIFICATION_MESSAGE = "هل يمكنك توضيح طلبك أكثر؟ لم أفهم ما الذي تحتاج المساعدة فيه بالتحديد."


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    ESCALATED = "escalated"
    REFUSED = "refused"
    NEEDS_CLARIFICATION = "needs_clarification"
    NEEDS_APPROVAL = "needs_approval"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROCESSING_ERROR = "processing_error"


@dataclass
class AnswerResult:
    status: AnswerStatus
    conversation: Conversation
    user_message: Message
    ai_message: Message | None = None
    answer: str | None = None
    citations: list[Citation] = field(default_factory=list)
    reason: str | None = None
    latency_ms: int = 0
    retrieval: RetrievalResult | None = None
    evidence: AnswerabilityDecision | None = None

    @property
    def ok(self) -> bool:
        return self.status is AnswerStatus.ANSWERED


def _extract_citations(text: str, chunks: list) -> tuple[list[CitationRef], list[str]]:
    """Return proposed refs and the ids that were not in the accepted evidence."""
    document_by_chunk = {chunk.chunk_id: chunk.document_id for chunk in chunks}
    refs: list[CitationRef] = []
    unknown: list[str] = []
    seen: set[uuid.UUID] = set()
    for match in _CHUNK_ID.finditer(text):
        try:
            chunk_id = uuid.UUID(match.group(1))
        except ValueError:
            continue
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        document_id = document_by_chunk.get(chunk_id)
        if document_id is None:
            unknown.append(str(chunk_id))
            continue
        refs.append(CitationRef(document_id=document_id, chunk_id=chunk_id))
    return refs, unknown


async def _audit(
    session: AsyncSession,
    conversation: Conversation,
    *,
    action: str,
    description: str,
    severity: str = "info",
    details: dict | None = None,
    actor_id: uuid.UUID | None = None,
) -> None:
    await record_event(
        session,
        tenant_id=conversation.tenant_id,
        actor_id=actor_id,
        action=action,
        resource_type="conversation",
        resource_id=str(conversation.id),
        description=description,
        details=details or {},
        severity=severity,
        actor_type="ai",
        conversation_id=conversation.id,
    )


async def answer_message(
    session: AsyncSession,
    *,
    conversation: Conversation,
    content: str,
    embedder,
    chat: ChatClient | None,
    sender_id: uuid.UUID | None = None,
    sender_type: str = MessageSenderType.CUSTOMER,
    top_k: int = 6,
) -> AnswerResult:
    """Run the full pipeline for one inbound message."""
    started = time.perf_counter()
    language = detect_language(content)
    user_message = await add_message(
        session,
        conversation,
        sender_type=sender_type,
        content=content,
        sender_id=sender_id,
        language="en" if language == "en" else "ar",
    )

    try:
        retrieval = await retrieve(
            session,
            tenant_id=conversation.tenant_id,
            query=content,
            embedder=embedder,
            top_k=top_k,
        )
        decision = assess_answerability(retrieval)

        # --- the application, not the model, decides whether to answer -----
        if decision.outcome is EvidenceOutcome.AMBIGUOUS:
            ai_message = await add_message(
                session,
                conversation,
                sender_type=MessageSenderType.SYSTEM,
                content=_CLARIFICATION_MESSAGE,
                metadata={
                    "status": AnswerStatus.NEEDS_CLARIFICATION.value,
                    "reason": decision.reason,
                    "evidence": decision.signals.as_dict(),
                },
            )
            await _audit(
                session,
                conversation,
                action="ai.answer_needs_clarification",
                description="clarification requested: query is underspecified",
                details={"reason": decision.reason, "evidence": decision.signals.as_dict()},
            )
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.NEEDS_CLARIFICATION,
                conversation=conversation,
                user_message=user_message,
                ai_message=ai_message,
                reason=decision.reason,
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
                evidence=decision,
            )

        # --- insufficient evidence: escalate, never invent ----------------
        if not decision.sufficient:
            await escalate_conversation(
                session, conversation, reason=f"no_evidence:{decision.reason}"
            )
            ai_message = await add_message(
                session,
                conversation,
                sender_type=MessageSenderType.SYSTEM,
                content=_ESCALATION_MESSAGE,
                metadata={
                    "status": AnswerStatus.ESCALATED.value,
                    "reason": decision.reason,
                    "evidence": decision.signals.as_dict(),
                },
            )
            await _audit(
                session,
                conversation,
                action="ai.answer_escalated",
                description="escalated: insufficient evidence",
                details={
                    "reason": decision.reason,
                    "outcome": decision.outcome.value,
                    "evidence": decision.signals.as_dict(),
                },
            )
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.ESCALATED,
                conversation=conversation,
                user_message=user_message,
                ai_message=ai_message,
                reason=decision.reason,
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
                evidence=decision,
            )

        # --- no generator configured --------------------------------------
        if chat is None:
            await _audit(
                session,
                conversation,
                action="ai.provider_unavailable",
                description="no chat client configured",
                severity="warning",
            )
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.PROVIDER_UNAVAILABLE,
                conversation=conversation,
                user_message=user_message,
                reason="chat_provider_not_configured",
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
                evidence=decision,
            )

        # Generate only from the chunks the gate accepted as evidence.
        prompt = build_grounded_prompt(content, list(decision.usable_chunks))
        try:
            answer = await chat.generate(system=SYSTEM_PROMPT, prompt=prompt)
        except ChatError as exc:
            await _audit(
                session,
                conversation,
                action="ai.provider_unavailable",
                description="chat generation failed",
                severity="error",
                details={"error": str(exc)[:300]},
            )
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.PROVIDER_UNAVAILABLE,
                conversation=conversation,
                user_message=user_message,
                reason="chat_provider_error",
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
                evidence=decision,
            )

        # --- citation validation ------------------------------------------
        refs, unknown = _extract_citations(answer, list(decision.usable_chunks))
        if unknown:
            await escalate_conversation(session, conversation, reason="invalid_citation")
            ai_message = await add_message(
                session,
                conversation,
                sender_type=MessageSenderType.SYSTEM,
                content=_REFUSAL_MESSAGE,
                metadata={"status": AnswerStatus.REFUSED.value, "unknown_ids": unknown},
            )
            await _audit(
                session,
                conversation,
                action="ai.answer_refused",
                description="model cited ids not present in evidence",
                severity="warning",
                details={"unknown_ids": unknown},
            )
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.REFUSED,
                conversation=conversation,
                user_message=user_message,
                ai_message=ai_message,
                reason="invalid_citation",
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
            )

        validation = await validate_citations(session, tenant_id=conversation.tenant_id, refs=refs)
        if not validation.all_valid or not validation.valid:
            await escalate_conversation(session, conversation, reason="unverifiable_citation")
            ai_message = await add_message(
                session,
                conversation,
                sender_type=MessageSenderType.SYSTEM,
                content=_REFUSAL_MESSAGE,
                metadata={"status": AnswerStatus.REFUSED.value},
            )
            await _audit(
                session,
                conversation,
                action="ai.answer_refused",
                description="citations failed database validation",
                severity="warning",
            )
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.REFUSED,
                conversation=conversation,
                user_message=user_message,
                ai_message=ai_message,
                reason="unverifiable_citation",
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
            )

        latency = int((time.perf_counter() - started) * 1000)
        ai_message = await add_message(
            session,
            conversation,
            sender_type=MessageSenderType.AI,
            content=answer,
            metadata={
                "status": AnswerStatus.ANSWERED.value,
                "citations": [citation.as_dict() for citation in validation.valid],
                "latency_ms": latency,
                "evidence": decision.signals.as_dict(),
            },
            ai_used=True,
            ai_model=getattr(chat, "model", "unknown"),
            ai_response_time_ms=latency,
        )
        await _audit(
            session,
            conversation,
            action="ai.answer_answered",
            description="grounded answer produced",
            details={
                "citations": len(validation.valid),
                "latency_ms": latency,
                "model": getattr(chat, "model", "unknown"),
                "evidence": decision.signals.as_dict(),
            },
        )
        await session.commit()
        return AnswerResult(
            status=AnswerStatus.ANSWERED,
            conversation=conversation,
            user_message=user_message,
            ai_message=ai_message,
            answer=answer,
            citations=validation.valid,
            latency_ms=latency,
            retrieval=retrieval,
            evidence=decision,
        )

    except Exception as exc:  # noqa: BLE001 - converted to a typed outcome
        await session.rollback()
        try:
            await _audit(
                session,
                conversation,
                action="ai.processing_error",
                description="unhandled error in answer pipeline",
                severity="error",
                details={"error": str(exc)[:300]},
            )
            await session.commit()
        except Exception:  # noqa: BLE001 - never mask the original failure
            await session.rollback()
        return AnswerResult(
            status=AnswerStatus.PROCESSING_ERROR,
            conversation=conversation,
            user_message=user_message,
            reason=type(exc).__name__,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


def citations_from_result(result: AnswerResult) -> list[dict]:
    return [citation.as_dict() for citation in result.citations]
