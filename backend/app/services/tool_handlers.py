"""Read handlers behind the typed tool registry.

Every handler receives the caller's ``ToolContext`` and reads only within
``ctx.principal.tenant_id``. None of them accept a tenant, a user id or an
authorisation flag from the model: those are supplied by the server, so a model
that is talked into "look at tenant X" has no parameter in which to say it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Conversation, Customer, SupportCase
from app.services.citations import _excerpt
from app.services.retrieval import retrieve

# ---------------------------------------------------------------------------
# Input schemas. ``extra="forbid"`` makes an unexpected key an error rather
# than a silently ignored one, and every string is bounded.
# ---------------------------------------------------------------------------


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SearchKnowledgeInput(_Input):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=5, ge=1, le=20)


class GetCustomerInput(_Input):
    customer_id: uuid.UUID


class GetCustomerHistoryInput(_Input):
    customer_id: uuid.UUID
    limit: int = Field(default=10, ge=1, le=50)


class GetCustomerCasesInput(_Input):
    customer_id: uuid.UUID
    status: str | None = Field(default=None, max_length=20)
    limit: int = Field(default=10, ge=1, le=50)


class CreateSupportCaseInput(_Input):
    customer_id: uuid.UUID
    subject: str = Field(min_length=3, max_length=500)
    description: str = Field(min_length=3, max_length=5000)
    priority: str = Field(default="normal", pattern="^(low|normal|high|urgent)$")
    conversation_id: uuid.UUID | None = None


class UpdateSupportCaseInput(_Input):
    case_id: uuid.UUID
    expected_version: int = Field(ge=1)
    status: str | None = Field(default=None, pattern="^(open|pending|resolved|closed)$")
    priority: str | None = Field(default=None, pattern="^(low|normal|high|urgent)$")
    resolution: str | None = Field(default=None, max_length=5000)
    assigned_to: uuid.UUID | None = None


class RequestApprovalInput(_Input):
    action_type: str = Field(min_length=1, max_length=100)
    action_description: str = Field(min_length=1, max_length=2000)
    priority: str = Field(default="normal", pattern="^(low|normal|high|urgent)$")
    expires_in_seconds: int | None = Field(default=None, ge=60, le=604800)


class CreateEscalationInput(_Input):
    conversation_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=2000)
    priority: str = Field(default="normal", pattern="^(low|normal|high|urgent)$")


# ---------------------------------------------------------------------------
# Output schemas
# ---------------------------------------------------------------------------


class _Output(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KnowledgeHit(_Output):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    document_version: int
    excerpt: str
    score: float
    effective_from: datetime | None = None


class SearchKnowledgeOutput(_Output):
    query: str
    hits: list[KnowledgeHit]


class CustomerOutput(_Output):
    customer_id: uuid.UUID
    name: str | None
    email: str | None
    phone: str | None
    status: str
    loyalty_tier: str | None
    preferred_language: str


class ConversationSummary(_Output):
    conversation_id: uuid.UUID
    status: str
    channel: str
    language: str
    priority: str
    started_at: datetime
    ended_at: datetime | None
    summary: str | None


class CustomerHistoryOutput(_Output):
    customer_id: uuid.UUID
    conversations: list[ConversationSummary]


class CaseSummary(_Output):
    case_id: uuid.UUID
    case_number: str
    subject: str
    status: str
    priority: str
    created_at: datetime
    closed_at: datetime | None


class CustomerCasesOutput(_Output):
    customer_id: uuid.UUID
    cases: list[CaseSummary]


class CreateSupportCaseOutput(_Output):
    case_id: uuid.UUID
    case_number: str
    subject: str
    status: str
    priority: str
    created_at: datetime


class UpdateSupportCaseOutput(_Output):
    case_id: uuid.UUID
    status: str
    priority: str
    resolution: str | None
    assigned_to: uuid.UUID | None
    version: int
    updated_at: datetime


class RequestApprovalOutput(_Output):
    approval_id: uuid.UUID
    status: str
    expires_at: datetime | None


class CreateEscalationOutput(_Output):
    conversation_id: uuid.UUID
    status: str
    escalation_reason: str | None


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


async def search_knowledge(ctx, args: SearchKnowledgeInput) -> SearchKnowledgeOutput:
    result = await retrieve(
        ctx.session,
        tenant_id=ctx.principal.tenant_id,
        query=args.query,
        embedder=ctx.embedder,
        top_k=args.limit,
    )
    return SearchKnowledgeOutput(
        query=args.query,
        hits=[
            KnowledgeHit(
                chunk_id=chunk.chunk_id,
                document_id=chunk.document_id,
                document_title=chunk.document_title,
                document_version=chunk.document_version,
                excerpt=_excerpt(chunk.text),
                score=round(chunk.score, 4),
                effective_from=chunk.effective_from,
            )
            for chunk in result.chunks
        ],
    )


async def _customer(session: AsyncSession, tenant_id: uuid.UUID, customer_id: uuid.UUID):
    return (
        await session.execute(
            select(Customer).where(Customer.id == customer_id, Customer.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()


async def get_customer(ctx, args: GetCustomerInput) -> CustomerOutput:
    customer = await _customer(ctx.session, ctx.principal.tenant_id, args.customer_id)
    if customer is None:
        raise LookupError("customer not found")
    return CustomerOutput(
        customer_id=customer.id,
        name=customer.name,
        email=customer.email,
        phone=customer.phone,
        status=customer.status,
        loyalty_tier=customer.loyalty_tier,
        preferred_language=customer.preferred_language,
    )


async def get_customer_history(ctx, args: GetCustomerHistoryInput) -> CustomerHistoryOutput:
    if await _customer(ctx.session, ctx.principal.tenant_id, args.customer_id) is None:
        raise LookupError("customer not found")

    rows = (
        (
            await ctx.session.execute(
                select(Conversation)
                .where(
                    Conversation.tenant_id == ctx.principal.tenant_id,
                    Conversation.customer_id == args.customer_id,
                )
                .order_by(Conversation.started_at.desc())
                .limit(args.limit)
            )
        )
        .scalars()
        .all()
    )
    return CustomerHistoryOutput(
        customer_id=args.customer_id,
        conversations=[
            ConversationSummary(
                conversation_id=row.id,
                status=row.status,
                channel=row.channel,
                language=row.language,
                priority=row.priority,
                started_at=row.started_at,
                ended_at=row.ended_at,
                summary=row.summary,
            )
            for row in rows
        ],
    )


async def get_customer_cases(ctx, args: GetCustomerCasesInput) -> CustomerCasesOutput:
    if await _customer(ctx.session, ctx.principal.tenant_id, args.customer_id) is None:
        raise LookupError("customer not found")

    query = select(SupportCase).where(
        SupportCase.tenant_id == ctx.principal.tenant_id,
        SupportCase.customer_id == args.customer_id,
    )
    if args.status:
        query = query.where(SupportCase.status == args.status)
    query = query.order_by(SupportCase.created_at.desc()).limit(args.limit)

    rows = (await ctx.session.execute(query)).scalars().all()
    return CustomerCasesOutput(
        customer_id=args.customer_id,
        cases=[
            CaseSummary(
                case_id=row.id,
                case_number=row.case_number,
                subject=row.subject,
                status=row.status,
                priority=row.priority,
                created_at=row.created_at,
                closed_at=row.closed_at,
            )
            for row in rows
        ],
    )


# ---------------------------------------------------------------------------
# Write handlers. They run only through ``execute_approved`` (Phase 6), never
# from a direct dispatch: the registry keeps ``enabled=False`` for every tool
# that needs approval, and the dispatcher refuses those.
# ---------------------------------------------------------------------------


async def create_support_case(ctx, args: CreateSupportCaseInput) -> CreateSupportCaseOutput:
    customer = await _customer(ctx.session, ctx.principal.tenant_id, args.customer_id)
    if customer is None:
        raise LookupError("customer not found")

    case = SupportCase(
        tenant_id=ctx.principal.tenant_id,
        customer_id=args.customer_id,
        conversation_id=args.conversation_id,
        case_number=f"CASE-{uuid.uuid4().hex[:8].upper()}",
        subject=args.subject,
        description=args.description,
        priority=args.priority,
        status="open",
        created_by=ctx.principal.user_id,
    )
    ctx.session.add(case)
    await ctx.session.flush()
    return CreateSupportCaseOutput(
        case_id=case.id,
        case_number=case.case_number,
        subject=case.subject,
        status=case.status,
        priority=case.priority,
        created_at=case.created_at,
    )


async def update_support_case(ctx, args: UpdateSupportCaseInput) -> UpdateSupportCaseOutput:
    case = (
        await ctx.session.execute(
            select(SupportCase).where(
                SupportCase.id == args.case_id,
                SupportCase.tenant_id == ctx.principal.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if case is None:
        raise LookupError("case not found")
    if case.version != args.expected_version:
        raise RuntimeError(
            f"case version changed: expected {args.expected_version}, found {case.version}"
        )

    if args.status is not None:
        case.status = args.status
        case.closed_at = datetime.now(UTC) if args.status in {"resolved", "closed"} else None
    if args.priority is not None:
        case.priority = args.priority
    if args.resolution is not None:
        case.resolution = args.resolution
    if args.assigned_to is not None:
        case.assigned_to = args.assigned_to
    case.version += 1
    await ctx.session.flush()

    return UpdateSupportCaseOutput(
        case_id=case.id,
        status=case.status,
        priority=case.priority,
        resolution=case.resolution,
        assigned_to=case.assigned_to,
        version=case.version,
        updated_at=case.updated_at,
    )


async def request_approval(ctx, args: RequestApprovalInput) -> RequestApprovalOutput:
    """Raise a human task. It authorises nothing by itself."""
    from app.models import Approval
    from app.models.approval import ApprovalStatus

    approval = Approval(
        tenant_id=ctx.principal.tenant_id,
        requester_id=ctx.principal.user_id,
        action_type=args.action_type,
        action_description=args.action_description,
        action_details={},
        priority=args.priority,
        expires_in_seconds=args.expires_in_seconds,
        status=ApprovalStatus.PENDING,
        expires_at=(
            datetime.now(UTC) + timedelta(seconds=args.expires_in_seconds)
            if args.expires_in_seconds
            else None
        ),
    )
    ctx.session.add(approval)
    await ctx.session.flush()
    return RequestApprovalOutput(
        approval_id=approval.id,
        status=approval.status,
        expires_at=approval.expires_at,
    )


async def create_escalation(ctx, args: CreateEscalationInput) -> CreateEscalationOutput:
    from app.services.conversations import escalate_conversation

    conversation = (
        await ctx.session.execute(
            select(Conversation).where(
                Conversation.id == args.conversation_id,
                Conversation.tenant_id == ctx.principal.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise LookupError("conversation not found")

    conversation.priority = args.priority
    await escalate_conversation(ctx.session, conversation, reason=args.reason)
    return CreateEscalationOutput(
        conversation_id=conversation.id,
        status=conversation.status,
        escalation_reason=conversation.escalation_reason,
    )
