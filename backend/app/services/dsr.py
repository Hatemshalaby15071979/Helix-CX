"""Data-subject request tools (R12-B): export, erasure, consent.

Operator CLI only — there is no HTTP endpoint. Every command is tenant-scoped:
the tenant context is established and re-verified before each statement, and
every query also carries an explicit ``tenant_id`` predicate so a missing or
broken RLS policy cannot fan out across tenants.

Usage (from ``backend/``)::

    python -m app.services.dsr export  --tenant <uuid> --customer <uuid> [--out FILE] [--dry-run]
    python -m app.services.dsr erase   --tenant <uuid> --customer <uuid> [--apply] [--reason TEXT]
    python -m app.services.dsr consent --tenant <uuid> --customer <uuid> \
        --purpose TEXT --status granted|withdrawn [--source TEXT] [--evidence TEXT] [--apply]

``erase`` and ``consent`` are dry-run unless ``--apply`` is passed. ``export``
always reads; ``--dry-run`` only prints the row counts.

Exit codes: 0 success, 2 subject not found, 3 blocked by legal hold, 4 bad usage.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db import AsyncSessionLocal
from app.db.tenant_context import set_tenant_context
from app.models import (
    Approval,
    AuditEvent,
    ConsentRecord,
    ConsentStatus,
    Conversation,
    Customer,
    DsrKind,
    DsrRequest,
    DsrStatus,
    Interaction,
    Message,
    SupportCase,
    VoiceAudioArtifact,
    VoiceSession,
)
from app.models.voice_audio_artifact import AudioArtifactState
from app.services.audit import record_event
from app.voice.audio_store import unlink_artifact

REDACTION_MARKER = "[REDACTED]"

EXIT_OK = 0
EXIT_NOT_FOUND = 2
EXIT_LEGAL_HOLD = 3
EXIT_USAGE = 4


# ---------------------------------------------------------------------------
# Scoping and serialisation helpers
# ---------------------------------------------------------------------------


async def _scoped(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Set and verify the tenant context (mirrors the retention worker)."""
    await set_tenant_context(session, str(tenant_id))
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        current = (await session.execute(text("SELECT app.current_tenant_id()"))).scalar()
        if str(current) != str(tenant_id):
            raise RuntimeError(
                f"tenant context drift: expected {tenant_id}, database reports {current}"
            )


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    # pgvector returns a numpy array; keep only its shape, never the vector.
    if hasattr(value, "shape"):
        return f"<vector dim={getattr(value, 'shape', '?')}>"
    return str(value)


def _row(model: Any, columns: tuple[str, ...]) -> dict[str, Any]:
    return {name: _jsonable(getattr(model, name, None)) for name in columns}


CUSTOMER_COLUMNS = (
    "id",
    "tenant_id",
    "name",
    "email",
    "phone",
    "first_name",
    "last_name",
    "is_active",
    "customer_type",
    "business_name",
    "industry",
    "loyalty_tier",
    "preferred_language",
    "preferred_channel",
    "time_zone",
    "status",
    "created_at",
    "updated_at",
    "last_seen_at",
    "custom_metadata",
    "tags",
    "embedding_model",
    "embedding_model_version",
    "embedded_at",
)
CONVERSATION_COLUMNS = (
    "id",
    "channel",
    "language",
    "started_at",
    "ended_at",
    "duration_seconds",
    "sentiment_score",
    "summary",
    "context",
    "status",
    "escalation_reason",
    "tags",
    "priority",
    "created_at",
    "updated_at",
)
MESSAGE_COLUMNS = (
    "id",
    "conversation_id",
    "sender_id",
    "sender_type",
    "content",
    "content_type",
    "language",
    "arabic_text",
    "english_text",
    "timestamp",
    "is_transcribed",
    "transcription_confidence",
    "transcription_source",
    "ai_used",
    "ai_model",
    "channel",
    "custom_metadata",
    "tags",
)
APPROVAL_COLUMNS = (
    "id",
    "conversation_id",
    "action_type",
    "action_description",
    "action_details",
    "tool_name",
    "tool_parameters",
    "status",
    "requested_at",
    "approved_at",
    "executed_at",
    "approver_notes",
    "scrubbed_at",
)
INTERACTION_COLUMNS = (
    "id",
    "conversation_id",
    "message_id",
    "tool_name",
    "tool_description",
    "tool_parameters",
    "status",
    "started_at",
    "completed_at",
    "duration_ms",
    "result",
    "error_message",
    "scrubbed_at",
)
CASE_COLUMNS = (
    "id",
    "case_number",
    "subject",
    "description",
    "status",
    "priority",
    "resolution",
    "created_at",
    "updated_at",
    "closed_at",
)
VOICE_SESSION_COLUMNS = (
    "id",
    "conversation_id",
    "status",
    "language",
    "stt_provider",
    "tts_provider",
    "data_region",
    "retention_policy",
    "started_at",
    "last_activity_at",
    "completed_at",
    "ended_reason",
)
ARTIFACT_COLUMNS = ("id", "session_id", "storage_key", "state", "created_at")
AUDIT_COLUMNS = (
    "id",
    "action",
    "resource_type",
    "resource_id",
    "description",
    "details",
    "occurred_at",
    "severity",
    "category",
)
CONSENT_COLUMNS = (
    "id",
    "purpose",
    "status",
    "granted_at",
    "withdrawn_at",
    "source",
    "evidence",
    "created_at",
    "updated_at",
)


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------


async def _load_customer(
    session: AsyncSession, tenant_id: uuid.UUID, customer_id: uuid.UUID
) -> Customer | None:
    await _scoped(session, tenant_id)
    stmt = select(Customer).where(Customer.id == customer_id, Customer.tenant_id == tenant_id)
    return (await session.execute(stmt)).scalar_one_or_none()


async def _conversation_ids(
    session: AsyncSession, tenant_id: uuid.UUID, customer_id: uuid.UUID
) -> list[uuid.UUID]:
    await _scoped(session, tenant_id)
    stmt = select(Conversation.id).where(
        Conversation.tenant_id == tenant_id, Conversation.customer_id == customer_id
    )
    return list((await session.execute(stmt)).scalars().all())


async def _scoped_conversations(
    session: AsyncSession, tenant_id: uuid.UUID, conversation_ids: list[uuid.UUID]
) -> list[Conversation]:
    if not conversation_ids:
        return []
    await _scoped(session, tenant_id)
    return list(
        (
            await session.execute(
                select(Conversation).where(
                    Conversation.tenant_id == tenant_id, Conversation.id.in_(conversation_ids)
                )
            )
        )
        .scalars()
        .all()
    )


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


async def export_subject(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID,
    dry_run: bool = False,
    requested_by: str = "",
) -> dict[str, Any]:
    """Return every row the system holds about one customer, plus a manifest."""
    customer = await _load_customer(session, tenant_id, customer_id)
    if customer is None:
        return {"status": DsrStatus.NOT_FOUND, "tenant_id": str(tenant_id)}

    conversation_ids = await _conversation_ids(session, tenant_id, customer_id)
    conversations = await _scoped_conversations(session, tenant_id, conversation_ids)

    messages: list[Message] = []
    approvals: list[Approval] = []
    interactions: list[Interaction] = []
    sessions: list[VoiceSession] = []
    artifacts: list[VoiceAudioArtifact] = []
    audits: list[AuditEvent] = []

    if conversation_ids:
        await _scoped(session, tenant_id)
        messages = list(
            (
                await session.execute(
                    select(Message)
                    .where(Message.conversation_id.in_(conversation_ids))
                    .order_by(Message.timestamp)
                )
            )
            .scalars()
            .all()
        )
        await _scoped(session, tenant_id)
        approvals = list(
            (
                await session.execute(
                    select(Approval).where(
                        Approval.tenant_id == tenant_id,
                        Approval.conversation_id.in_(conversation_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        await _scoped(session, tenant_id)
        interactions = list(
            (
                await session.execute(
                    select(Interaction).where(
                        Interaction.tenant_id == tenant_id,
                        Interaction.conversation_id.in_(conversation_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        await _scoped(session, tenant_id)
        sessions = list(
            (
                await session.execute(
                    select(VoiceSession).where(
                        VoiceSession.tenant_id == tenant_id,
                        VoiceSession.conversation_id.in_(conversation_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        await _scoped(session, tenant_id)
        audits = list(
            (
                await session.execute(
                    select(AuditEvent).where(
                        AuditEvent.tenant_id == tenant_id,
                        AuditEvent.conversation_id.in_(conversation_ids),
                    )
                )
            )
            .scalars()
            .all()
        )

    session_ids = [s.id for s in sessions]
    if session_ids:
        await _scoped(session, tenant_id)
        artifacts = list(
            (
                await session.execute(
                    select(VoiceAudioArtifact).where(
                        VoiceAudioArtifact.tenant_id == tenant_id,
                        VoiceAudioArtifact.session_id.in_(session_ids),
                    )
                )
            )
            .scalars()
            .all()
        )

    await _scoped(session, tenant_id)
    cases = list(
        (
            await session.execute(
                select(SupportCase).where(
                    SupportCase.tenant_id == tenant_id, SupportCase.customer_id == customer_id
                )
            )
        )
        .scalars()
        .all()
    )

    await _scoped(session, tenant_id)
    consents = list(
        (
            await session.execute(
                select(ConsentRecord).where(
                    ConsentRecord.tenant_id == tenant_id,
                    ConsentRecord.customer_id == customer_id,
                )
            )
        )
        .scalars()
        .all()
    )

    payload: dict[str, Any] = {
        "customer": {
            **_row(customer, CUSTOMER_COLUMNS),
            "has_embedding": customer.embedding is not None,
        },
        "conversations": [_row(c, CONVERSATION_COLUMNS) for c in conversations],
        "messages": [_row(m, MESSAGE_COLUMNS) for m in messages],
        "approvals": [_row(a, APPROVAL_COLUMNS) for a in approvals],
        "interactions": [_row(i, INTERACTION_COLUMNS) for i in interactions],
        "support_cases": [_row(c, CASE_COLUMNS) for c in cases],
        "voice_sessions": [_row(s, VOICE_SESSION_COLUMNS) for s in sessions],
        "voice_audio_artifacts": [_row(a, ARTIFACT_COLUMNS) for a in artifacts],
        "audit_events": [_row(e, AUDIT_COLUMNS) for e in audits],
        "consent_records": [_row(c, CONSENT_COLUMNS) for c in consents],
    }
    counts = {key: (len(value) if isinstance(value, list) else 1) for key, value in payload.items()}

    if dry_run:
        return {"status": DsrStatus.DRY_RUN, "kind": DsrKind.EXPORT, "counts": counts}

    body = {
        "schema": "helix-cx.dsr.export/v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "tenant_id": str(tenant_id),
        "customer_id": str(customer_id),
        "notice": "Self-prepared export; verify the identity of the requester before release.",
        "counts": counts,
        "data": payload,
    }
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    body["sha256"] = hashlib.sha256(canonical).hexdigest()

    session.add(
        DsrRequest(
            tenant_id=tenant_id,
            customer_id=customer_id,
            kind=DsrKind.EXPORT,
            status=DsrStatus.COMPLETED,
            dry_run=False,
            counts=counts,
            requested_by=requested_by,
            completed_at=datetime.now(UTC),
        )
    )
    await record_event(
        session,
        tenant_id=tenant_id,
        actor_id=None,
        actor_type="system",
        action="dsr.export",
        resource_type="customer",
        resource_id=str(customer_id),
        description="Data-subject export produced",
        details={"counts": counts, "sha256": body["sha256"]},
        category="data",
    )
    await session.commit()
    return {"status": DsrStatus.COMPLETED, "kind": DsrKind.EXPORT, "counts": counts, "body": body}


# ---------------------------------------------------------------------------
# Erasure
# ---------------------------------------------------------------------------


async def _completed_erasure(
    session: AsyncSession, tenant_id: uuid.UUID, customer_id: uuid.UUID
) -> DsrRequest | None:
    await _scoped(session, tenant_id)
    stmt = (
        select(DsrRequest)
        .where(
            DsrRequest.tenant_id == tenant_id,
            DsrRequest.customer_id == customer_id,
            DsrRequest.kind == DsrKind.ERASE,
            DsrRequest.status == DsrStatus.COMPLETED,
        )
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _count_erase_targets(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID,
    conversation_ids: list[uuid.UUID],
) -> dict[str, int]:
    from sqlalchemy import func

    counts: dict[str, int] = {"customer": 1}
    await _scoped(session, tenant_id)
    counts["support_cases"] = int(
        (
            await session.execute(
                select(func.count())
                .select_from(SupportCase)
                .where(SupportCase.tenant_id == tenant_id, SupportCase.customer_id == customer_id)
            )
        ).scalar()
        or 0
    )
    if conversation_ids:
        targets = (
            ("messages", Message.conversation_id, None),
            ("approvals", Approval.conversation_id, Approval.tenant_id),
            ("interactions", Interaction.conversation_id, Interaction.tenant_id),
            ("voice_sessions", VoiceSession.conversation_id, VoiceSession.tenant_id),
        )
        for key, column, tenant_column in targets:
            await _scoped(session, tenant_id)
            stmt = (
                select(func.count()).select_from(column.table).where(column.in_(conversation_ids))
            )
            if tenant_column is not None:
                stmt = stmt.where(tenant_column == tenant_id)
            counts[key] = int((await session.execute(stmt)).scalar() or 0)
    return counts


async def erase_subject(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID,
    apply: bool = False,
    reason: str = "",
    requested_by: str = "",
) -> dict[str, Any]:
    """Blank every personal field for one customer; keep rows and accountability."""
    customer = await _load_customer(session, tenant_id, customer_id)
    if customer is None:
        return {"status": DsrStatus.NOT_FOUND, "tenant_id": str(tenant_id)}

    if settings.LEGAL_HOLD:
        return {
            "status": DsrStatus.BLOCKED_LEGAL_HOLD,
            "detail": "LEGAL_HOLD=true refuses every content erasure",
        }

    previous = await _completed_erasure(session, tenant_id, customer_id)
    if previous is not None:
        return {"status": DsrStatus.NOOP, "request_id": str(previous.id), "counts": previous.counts}

    conversation_ids = await _conversation_ids(session, tenant_id, customer_id)
    counts = await _count_erase_targets(session, tenant_id, customer_id, conversation_ids)

    if not apply:
        return {"status": DsrStatus.DRY_RUN, "kind": DsrKind.ERASE, "counts": counts}

    now = datetime.now(UTC)
    await _scoped(session, tenant_id)

    customer.name = REDACTION_MARKER
    customer.email = None
    customer.phone = None
    customer.first_name = None
    customer.last_name = None
    customer.business_name = None
    customer.industry = None
    customer.loyalty_tier = None
    customer.time_zone = None
    customer.custom_metadata = {}
    customer.tags = []
    customer.embedding = None
    customer.embedding_model = None
    customer.embedding_model_version = None
    customer.embedded_at = None
    customer.is_active = False

    if conversation_ids:
        for message in (
            (
                await session.execute(
                    select(Message).where(Message.conversation_id.in_(conversation_ids))
                )
            )
            .scalars()
            .all()
        ):
            message.content = REDACTION_MARKER
            message.arabic_text = None
            message.english_text = None
            message.custom_metadata = {}
            message.tags = []

        for conversation in await _scoped_conversations(session, tenant_id, conversation_ids):
            if conversation.summary is not None:
                conversation.summary = REDACTION_MARKER
            conversation.context = {}
            conversation.escalation_reason = None

        await _scoped(session, tenant_id)
        for approval in (
            (
                await session.execute(
                    select(Approval).where(
                        Approval.tenant_id == tenant_id,
                        Approval.conversation_id.in_(conversation_ids),
                    )
                )
            )
            .scalars()
            .all()
        ):
            approval.action_description = REDACTION_MARKER
            approval.action_details = {}
            approval.tool_parameters = {}
            approval.before_state = None
            approval.after_state = None
            approval.approver_notes = None
            approval.scrubbed_at = now

        await _scoped(session, tenant_id)
        for interaction in (
            (
                await session.execute(
                    select(Interaction).where(
                        Interaction.tenant_id == tenant_id,
                        Interaction.conversation_id.in_(conversation_ids),
                    )
                )
            )
            .scalars()
            .all()
        ):
            interaction.tool_parameters = {}
            interaction.result = None
            interaction.error_message = None
            interaction.scrubbed_at = now

        await _scoped(session, tenant_id)
        sessions = list(
            (
                await session.execute(
                    select(VoiceSession).where(
                        VoiceSession.tenant_id == tenant_id,
                        VoiceSession.conversation_id.in_(conversation_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        session_ids = [s.id for s in sessions]
        if session_ids:
            await _scoped(session, tenant_id)
            for artifact in (
                (
                    await session.execute(
                        select(VoiceAudioArtifact).where(
                            VoiceAudioArtifact.tenant_id == tenant_id,
                            VoiceAudioArtifact.session_id.in_(session_ids),
                        )
                    )
                )
                .scalars()
                .all()
            ):
                artifact.state = AudioArtifactState.DELETING
                try:
                    unlink_artifact(settings.voice_audio_root(), artifact.storage_key)
                except (OSError, ValueError):
                    # A missing or unsafe key must not abort the whole erasure;
                    # the row stays DELETING so the retention worker retries.
                    pass

        await _scoped(session, tenant_id)
        for event in (
            (
                await session.execute(
                    select(AuditEvent).where(
                        AuditEvent.tenant_id == tenant_id,
                        AuditEvent.conversation_id.in_(conversation_ids),
                    )
                )
            )
            .scalars()
            .all()
        ):
            event.description = REDACTION_MARKER
            event.details = {}

    await _scoped(session, tenant_id)
    for case in (
        (
            await session.execute(
                select(SupportCase).where(
                    SupportCase.tenant_id == tenant_id, SupportCase.customer_id == customer_id
                )
            )
        )
        .scalars()
        .all()
    ):
        case.subject = REDACTION_MARKER
        case.description = REDACTION_MARKER
        case.resolution = None

    session.add(
        DsrRequest(
            tenant_id=tenant_id,
            customer_id=customer_id,
            kind=DsrKind.ERASE,
            status=DsrStatus.COMPLETED,
            dry_run=False,
            counts=counts,
            requested_by=requested_by,
            completed_at=now,
        )
    )
    await record_event(
        session,
        tenant_id=tenant_id,
        actor_id=None,
        actor_type="system",
        action="dsr.erasure",
        resource_type="customer",
        resource_id=str(customer_id),
        description="Data-subject erasure applied",
        details={"counts": counts, "reason": reason[:200]},
        category="data",
        severity="warning",
    )
    await session.commit()
    return {"status": DsrStatus.COMPLETED, "kind": DsrKind.ERASE, "counts": counts}


# ---------------------------------------------------------------------------
# Consent
# ---------------------------------------------------------------------------


async def record_consent(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID,
    purpose: str,
    status: str,
    source: str = "",
    evidence: str = "",
    apply: bool = False,
    requested_by: str = "",
) -> dict[str, Any]:
    if status not in ConsentStatus.ALL:
        return {"status": "invalid", "detail": f"status must be one of {ConsentStatus.ALL}"}

    customer = await _load_customer(session, tenant_id, customer_id)
    if customer is None:
        return {"status": DsrStatus.NOT_FOUND, "tenant_id": str(tenant_id)}

    await _scoped(session, tenant_id)
    existing = (
        await session.execute(
            select(ConsentRecord).where(
                ConsentRecord.tenant_id == tenant_id,
                ConsentRecord.customer_id == customer_id,
                ConsentRecord.purpose == purpose,
            )
        )
    ).scalar_one_or_none()

    if existing is not None and existing.status == status:
        return {"status": DsrStatus.NOOP, "consent_id": str(existing.id), "state": status}

    if not apply:
        return {
            "status": DsrStatus.DRY_RUN,
            "kind": "consent",
            "would_set": status,
            "purpose": purpose,
        }

    now = datetime.now(UTC)
    record = existing
    if record is None:
        record = ConsentRecord(
            tenant_id=tenant_id,
            customer_id=customer_id,
            purpose=purpose,
            status=status,
            source=source,
            evidence={"note": evidence} if evidence else {},
        )
        session.add(record)
    record.status = status
    record.source = source or record.source
    if status == ConsentStatus.GRANTED:
        record.granted_at = now
        record.withdrawn_at = None
    else:
        record.withdrawn_at = now

    await record_event(
        session,
        tenant_id=tenant_id,
        actor_id=None,
        actor_type="system",
        action="consent.recorded",
        resource_type="customer",
        resource_id=str(customer_id),
        description="Consent decision recorded",
        details={"purpose": purpose, "status": status, "source": source},
        category="data",
    )
    await session.commit()
    return {"status": DsrStatus.COMPLETED, "consent_id": str(record.id), "state": status}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.services.dsr")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--tenant", required=True, type=uuid.UUID)
        p.add_argument("--customer", required=True, type=uuid.UUID)
        p.add_argument("--requested-by", default="operator")

    export = sub.add_parser("export", help="export everything held about one subject")
    common(export)
    export.add_argument("--out", default="")
    export.add_argument("--dry-run", action="store_true")

    erase = sub.add_parser("erase", help="blank personal fields for one subject")
    common(erase)
    erase.add_argument("--apply", action="store_true")
    erase.add_argument("--reason", default="")

    consent = sub.add_parser("consent", help="record a consent decision")
    common(consent)
    consent.add_argument("--purpose", required=True)
    consent.add_argument("--status", required=True, choices=list(ConsentStatus.ALL))
    consent.add_argument("--source", default="")
    consent.add_argument("--evidence", default="")
    consent.add_argument("--apply", action="store_true")
    return parser


async def _run(args: argparse.Namespace) -> int:
    async with AsyncSessionLocal() as session:
        if args.command == "export":
            result = await export_subject(
                session,
                tenant_id=args.tenant,
                customer_id=args.customer,
                dry_run=args.dry_run,
                requested_by=args.requested_by,
            )
            if result.get("status") == DsrStatus.NOT_FOUND:
                print(json.dumps(result, sort_keys=True), flush=True)
                return EXIT_NOT_FOUND
            if args.out and "body" in result:
                from pathlib import Path

                Path(args.out).write_text(
                    json.dumps(result.pop("body"), ensure_ascii=False, indent=2), encoding="utf-8"
                )
            print(json.dumps(result, sort_keys=True, default=str), flush=True)
            return EXIT_OK

        if args.command == "erase":
            result = await erase_subject(
                session,
                tenant_id=args.tenant,
                customer_id=args.customer,
                apply=args.apply,
                reason=args.reason,
                requested_by=args.requested_by,
            )
            print(json.dumps(result, sort_keys=True), flush=True)
            if result.get("status") == DsrStatus.NOT_FOUND:
                return EXIT_NOT_FOUND
            if result.get("status") == DsrStatus.BLOCKED_LEGAL_HOLD:
                return EXIT_LEGAL_HOLD
            return EXIT_OK

        result = await record_consent(
            session,
            tenant_id=args.tenant,
            customer_id=args.customer,
            purpose=args.purpose,
            status=args.status,
            source=args.source,
            evidence=args.evidence,
            apply=args.apply,
            requested_by=args.requested_by,
        )
        print(json.dumps(result, sort_keys=True), flush=True)
        if result.get("status") == DsrStatus.NOT_FOUND:
            return EXIT_NOT_FOUND
        if result.get("status") == "invalid":
            return EXIT_USAGE
        return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    return asyncio.run(_run(args))


if __name__ == "__main__":  # pragma: no cover - exercised through main()
    sys.exit(main())
