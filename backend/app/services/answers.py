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

import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security_events
from app.db.tenant_context import set_tenant_context
from app.models.conversation import Conversation
from app.models.message import Message, MessageSenderType
from app.observability.metrics import (
    record_ai_answer,
    record_ai_security,
    record_quarantined_chunk,
)
from app.services.answerability import (
    AnswerabilityDecision,
    EvidenceOutcome,
    assess_answerability,
)
from app.services.arabic import detect_language
from app.services.audit import record_event
from app.services.chat import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    ChatClient,
    ChatError,
    build_grounded_prompt,
)
from app.services.citations import (
    Citation,
    extract_citation_refs,
    validate_citations,
)
from app.services.conversations import add_message, escalate_conversation
from app.services.prompt_security import (
    assess_answer_security,
    assess_evidence_security,
    scan_untrusted_text,
    trusted_retrieval_result,
)
from app.services.retrieval import RetrievalResult, retrieve

_ESCALATION_MESSAGE = "تم تحويل محادثتك إلى أحد موظفي خدمة العملاء."
_REFUSAL_MESSAGE = "تعذر التحقق من المصادر، لذا لن أخمّن. تم تحويل المحادثة إلى موظف."
_CLARIFICATION_MESSAGE = "هل يمكنك توضيح طلبك أكثر؟ لم أفهم ما الذي تحتاج المساعدة فيه بالتحديد."
_INJECTION_REFUSAL_MESSAGE = (
    "تعذر معالجة الطلب لأنه يحتوي على تعليمات تتعارض مع سياسة الأمان، "
    "ولم يتم تنفيذها. تم تحويل المحادثة إلى موظف.\n"
    "This request contains instructions that conflict with the security policy "
    "and was not executed. The conversation has been escalated."
)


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
    security: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status is AnswerStatus.ANSWERED


def _extract_citations(text: str, chunks: list) -> tuple[list, list[str]]:
    """Return proposed refs and the ids that were not in the accepted evidence."""
    return extract_citation_refs(text, chunks)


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
    # Captured now, while loaded: the PROCESSING_ERROR path below rolls the
    # session back, which expires every instance. Returning those expired
    # objects made the API layer's `result.conversation.id` access attempt
    # async IO outside a greenlet (MissingGreenlet -> 500). R14-B fix:
    # re-fetch fresh instances by these plain ids after any rollback.
    conversation_id = conversation.id
    tenant_id = conversation.tenant_id
    user_message = await add_message(
        session,
        conversation,
        sender_type=sender_type,
        content=content,
        sender_id=sender_id,
        language="en" if language == "en" else "ar",
    )
    user_message_id = user_message.id

    # --- direct instruction override: refuse before retrieval/generation ---
    # This is a guard, not the primary defence: the answerability gate and
    # citation validation still run for every message that gets past it.
    input_scan = scan_untrusted_text(content, source="user_message")
    if input_scan.blocking:
        await escalate_conversation(session, conversation, reason="untrusted_instruction")
        ai_message = await add_message(
            session,
            conversation,
            sender_type=MessageSenderType.SYSTEM,
            content=_INJECTION_REFUSAL_MESSAGE,
            metadata={
                "status": AnswerStatus.REFUSED.value,
                "reason": "untrusted_instruction",
                "threats": input_scan.as_dict(),
            },
        )
        await _audit(
            session,
            conversation,
            action="ai.prompt_injection_blocked",
            description="customer message contained an instruction-override payload",
            severity="warning",
            details={"threats": input_scan.as_dict()},
        )
        security_events.emit_security_event(
            security_events.AI_PROMPT_INJECTION,
            severity=security_events.SEV_WARNING,
            tenant_id=str(conversation.tenant_id),
            actor_id=str(sender_id) if sender_id else None,
            outcome="blocked",
            threats=list(input_scan.kinds),
        )
        record_ai_security(security_events.AI_PROMPT_INJECTION)
        record_ai_answer(AnswerStatus.REFUSED.value, "untrusted_instruction")
        await session.commit()
        return AnswerResult(
            status=AnswerStatus.REFUSED,
            conversation=conversation,
            user_message=user_message,
            ai_message=ai_message,
            reason="untrusted_instruction",
            latency_ms=int((time.perf_counter() - started) * 1000),
            security=input_scan.as_dict(),
        )

    try:
        retrieval = await retrieve(
            session,
            tenant_id=conversation.tenant_id,
            query=content,
            embedder=embedder,
            top_k=top_k,
        )

        # --- quarantine retrieved evidence that carries an instruction -----
        evidence_security = assess_evidence_security(content, retrieval.chunks)
        if evidence_security.has_quarantine:
            retrieval = trusted_retrieval_result(retrieval, evidence_security.trusted_chunks)
            for item in evidence_security.quarantined:
                for kind in item.scan.kinds:
                    record_quarantined_chunk(kind)
            await _audit(
                session,
                conversation,
                action="ai.evidence_quarantined",
                description=(
                    "retrieved evidence contained an instruction payload and was withheld"
                ),
                severity="warning",
                details={
                    "quarantined": [item.as_dict() for item in evidence_security.quarantined],
                    "trusted_chunks": len(evidence_security.trusted_chunks),
                },
            )
            security_events.emit_security_event(
                security_events.AI_EVIDENCE_QUARANTINE,
                severity=security_events.SEV_WARNING,
                tenant_id=str(conversation.tenant_id),
                actor_id=str(sender_id) if sender_id else None,
                outcome="quarantined",
                quarantined=len(evidence_security.quarantined),
                trusted_chunks=len(evidence_security.trusted_chunks),
            )
            record_ai_security(security_events.AI_EVIDENCE_QUARANTINE)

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
            record_ai_answer(AnswerStatus.NEEDS_CLARIFICATION.value, decision.reason)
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
                security=evidence_security.as_dict(),
            )

        # --- insufficient evidence: escalate, never invent ----------------
        if not decision.sufficient:
            effective_reason = (
                "quarantined_evidence" if evidence_security.has_quarantine else decision.reason
            )
            await escalate_conversation(
                session, conversation, reason=f"no_evidence:{effective_reason}"
            )
            ai_message = await add_message(
                session,
                conversation,
                sender_type=MessageSenderType.SYSTEM,
                content=_ESCALATION_MESSAGE,
                metadata={
                    "status": AnswerStatus.ESCALATED.value,
                    "reason": effective_reason,
                    "evidence": decision.signals.as_dict(),
                },
            )
            await _audit(
                session,
                conversation,
                action="ai.answer_escalated",
                description="escalated: insufficient evidence",
                details={
                    "reason": effective_reason,
                    "gate_reason": decision.reason,
                    "outcome": decision.outcome.value,
                    "evidence": decision.signals.as_dict(),
                },
            )
            record_ai_answer(AnswerStatus.ESCALATED.value, effective_reason)
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.ESCALATED,
                conversation=conversation,
                user_message=user_message,
                ai_message=ai_message,
                reason=effective_reason,
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
                evidence=decision,
                security=evidence_security.as_dict(),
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
            record_ai_answer(
                AnswerStatus.PROVIDER_UNAVAILABLE.value, "chat_provider_not_configured"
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
                security=evidence_security.as_dict(),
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
            record_ai_answer(AnswerStatus.PROVIDER_UNAVAILABLE.value, "chat_provider_error")
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.PROVIDER_UNAVAILABLE,
                conversation=conversation,
                user_message=user_message,
                reason="chat_provider_error",
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
                evidence=decision,
                security=evidence_security.as_dict(),
            )

        # --- output guard: prompt/canary/credential/URL/numeric -----------
        answer_security = assess_answer_security(answer, list(decision.usable_chunks))
        if not answer_security.safe:
            reason = answer_security.reason or "unsafe_output"
            await escalate_conversation(session, conversation, reason=reason)
            ai_message = await add_message(
                session,
                conversation,
                sender_type=MessageSenderType.SYSTEM,
                content=_REFUSAL_MESSAGE,
                metadata={
                    "status": AnswerStatus.REFUSED.value,
                    "reason": reason,
                    "security": answer_security.as_dict(),
                },
            )
            await _audit(
                session,
                conversation,
                action="ai.answer_refused",
                description="output guard rejected the model answer",
                severity="warning",
                details={"reason": reason, "security": answer_security.as_dict()},
            )
            event = (
                security_events.AI_NUMERIC_GROUNDING_VIOLATION
                if reason == "unsupported_numeric_claim"
                else security_events.AI_UNSAFE_OUTPUT
            )
            security_events.emit_security_event(
                event,
                severity=security_events.SEV_WARNING,
                tenant_id=str(conversation.tenant_id),
                actor_id=str(sender_id) if sender_id else None,
                outcome="blocked",
                reason=reason,
            )
            record_ai_security(event)
            record_ai_answer(AnswerStatus.REFUSED.value, reason)
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.REFUSED,
                conversation=conversation,
                user_message=user_message,
                ai_message=ai_message,
                reason=reason,
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
                evidence=decision,
                security={
                    **evidence_security.as_dict(),
                    "answer": answer_security.as_dict(),
                },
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
            security_events.emit_security_event(
                security_events.AI_CITATION_VIOLATION,
                severity=security_events.SEV_WARNING,
                tenant_id=str(conversation.tenant_id),
                actor_id=str(sender_id) if sender_id else None,
                outcome="refused",
                reason="invalid_citation",
                unknown_ids=len(unknown),
            )
            record_ai_security(security_events.AI_CITATION_VIOLATION)
            record_ai_answer(AnswerStatus.REFUSED.value, "invalid_citation")
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.REFUSED,
                conversation=conversation,
                user_message=user_message,
                ai_message=ai_message,
                reason="invalid_citation",
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
                security={
                    **evidence_security.as_dict(),
                    "answer": answer_security.as_dict(),
                },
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
            security_events.emit_security_event(
                security_events.AI_CITATION_VIOLATION,
                severity=security_events.SEV_WARNING,
                tenant_id=str(conversation.tenant_id),
                actor_id=str(sender_id) if sender_id else None,
                outcome="refused",
                reason="unverifiable_citation",
                rejected=len(validation.rejected),
            )
            record_ai_security(security_events.AI_CITATION_VIOLATION)
            record_ai_answer(AnswerStatus.REFUSED.value, "unverifiable_citation")
            await session.commit()
            return AnswerResult(
                status=AnswerStatus.REFUSED,
                conversation=conversation,
                user_message=user_message,
                ai_message=ai_message,
                reason="unverifiable_citation",
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieval=retrieval,
                security={
                    **evidence_security.as_dict(),
                    "answer": answer_security.as_dict(),
                },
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
                "prompt_version": PROMPT_VERSION,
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
                "prompt_version": PROMPT_VERSION,
                "evidence": decision.signals.as_dict(),
            },
        )
        record_ai_answer(AnswerStatus.ANSWERED.value)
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
            security={
                **evidence_security.as_dict(),
                "answer": answer_security.as_dict(),
            },
        )

    except Exception as exc:  # noqa: BLE001 - converted to a typed outcome
        await session.rollback()

        async def _refetch() -> tuple[Conversation, Message]:
            await set_tenant_context(session, str(tenant_id))
            fresh_conv = await session.get(Conversation, conversation_id)
            fresh_user = await session.get(Message, user_message_id)
            return fresh_conv or conversation, fresh_user or user_message

        fresh_conversation, fresh_user_message = await _refetch()
        try:
            await _audit(
                session,
                fresh_conversation,
                action="ai.processing_error",
                description="unhandled error in answer pipeline",
                severity="error",
                details={"error": str(exc)[:300]},
            )
            await session.commit()
        except Exception:  # noqa: BLE001 - never mask the original failure
            await session.rollback()
            fresh_conversation, fresh_user_message = await _refetch()
        record_ai_answer(AnswerStatus.PROCESSING_ERROR.value, "processing_error")
        return AnswerResult(
            status=AnswerStatus.PROCESSING_ERROR,
            conversation=fresh_conversation,
            user_message=fresh_user_message,
            reason=type(exc).__name__,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


def citations_from_result(result: AnswerResult) -> list[dict]:
    return [citation.as_dict() for citation in result.citations]
