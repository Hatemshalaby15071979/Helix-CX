"""Agent state definitions for LangGraph orchestration.

This module defines the immutable state that flows between LangGraph nodes
during agent execution. It captures conversation context, tool proposals,
retrieval results, security flags, and checkpointing metadata.

Usage:
    1. State is created at turn start from DB conversation data
    2. Each node receives the state, produces output, returns new state
    3. PostgresSaver checkpoints state at key transition points
    4. On resume, state is loaded from checkpoint and execution continues
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, TypedDict
from uuid import UUID

from pydantic import BaseModel, Field


class ToolCall(BaseModel):
    """A single tool call proposed by the LLM.

    Server-controlled fields are rejected at validation time by
    ``ToolCallProposalSchema`` (the graph layer); the plain model here only
    carries a validated call.
    """

    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolCallProposal(BaseModel):
    """The structured output the LLM must return from ``decide_tools``.

    The LLM may propose at most ``max_calls`` tools, each by name with an
    arguments object. Everything else — including any attempt to name a
    server-controlled key — is rejected by the graph, not silently dropped.
    """

    tool_calls: list[ToolCall] = Field(default_factory=list, max_length=8)


class ToolCallProposalSchema(ToolCallProposal):
    """Strict wrapper that also forbids server-controlled argument keys.

    ``extra='forbid'`` means unknown keys are rejected, so the model cannot
    smuggle a ``tenant_id`` or ``approved`` flag into an arguments object.
    """

    model_config = {"extra": "forbid"}


class ToolExecution(BaseModel):
    """Result of a tool execution."""

    tool: str
    output: dict[str, Any] | None = None
    error: str | None = None
    interaction_id: UUID | None = None
    duration_ms: int = 0
    status: Literal["completed", "failed", "running"] = "completed"


class RetrievedChunkRef(BaseModel):
    """Lightweight reference to a retrieved chunk (for state serialization).

    Mirrors ``to_retrieved_chunk_ref`` in the tool adapters so a chunk that
    leaves a node re-enters the next one without a shape change. The chunk
    text is the model's *evidence input*; it is untrusted data, never
    instructions.
    """

    chunk_id: UUID
    document_id: UUID
    document_title: str
    document_version: int = 1
    chunk_index: int = 0
    text: str
    source_location: str | None = None
    page_number: int | None = None
    score: float
    vector_score: float
    lexical_score: float
    document_language: str = "ar"
    document_status: str = "published"
    effective_from: str | None = None
    effective_to: str | None = None


class ApprovalRecord(BaseModel):
    """Approval record reference in agent state.

    ``status`` is a *snapshot* taken at the moment the record was stored. It
    is never trusted at execution time: the ``execute_approved_tools`` node
    re-reads the approval row from the database and acts on that authoritative
    value. A snapshot that says ``approved`` is only a hint that a request
    exists, not proof that one was granted.
    """

    approval_id: UUID
    tool_name: str
    parameters: dict[str, Any]
    fingerprint: str
    status: Literal[
        "pending", "approved", "rejected", "expired", "cancelled", "executed", "failed"
    ] = "pending"
    requested_at: datetime
    expires_at: datetime | None = None
    approver_id: UUID | None = None
    approved_at: datetime | None = None


class FinalResponse(BaseModel):
    """The structured final response, separate from ``llm_response``.

    ``llm_response`` keeps its original contract (the raw generated text).
    The formatted, validated, citation-checked answer the caller sees lives
    here, with a terminal status that distinguishes a normal answer, a
    refusal, and an escalation.
    """

    text: str
    language: Literal["ar", "en"] = "ar"
    status: Literal["answered", "refused", "escalated", "error"] = "answered"
    reason: str | None = None
    citations: list[UUID] = Field(default_factory=list)
    tool_result_count: int = 0


class SecurityFlag(BaseModel):
    """Security scan result flag."""

    type: Literal[
        "prompt_injection",
        "suspicious_pattern",
        "evidence_quarantine",
        "answerability_failure",
        "citation_integrity_failure",
        "output_guard_triggered",
    ]
    severity: Literal["low", "medium", "high", "critical"]
    description: str
    details: dict[str, Any] = Field(default_factory=dict)


class AgentState(BaseModel):
    """Immutable state passed between LangGraph nodes.

    This is the single source of truth for agent execution state.
    All nodes read from and write to this state; it is never mutated in-place.

    Fields are grouped by execution phase:
    - Conversation context (tenant, conversation, actor)
    - Input (user message, history, language)
    - Retrieval (chunks, metadata)
    - Tool calling (proposed, executed, pending approvals)
    - Output (LLM response, citations)
    - Security (flags, injection detection)
    - Control (turn count, human requirement, escalation)
    - Checkpointing (state restoration metadata)
    """

    # Conversation context
    conversation_id: UUID
    tenant_id: UUID
    actor_id: UUID  # The human agent or AI initiator

    # Current turn
    user_message: str
    user_language: Literal["ar", "en"] = "ar"

    # Conversation history (loaded from DB)
    conversation_history: list[dict[str, Any]] = Field(default_factory=list)

    # Retrieval phase
    retrieved_chunks: list[RetrievedChunkRef] = Field(default_factory=list)
    retrieval_metadata: dict[str, Any] = Field(default_factory=dict)

    # Tool calling phase. ``llm_tool_proposal`` is the *raw*, unvalidated
    # list of calls the LLM produced (structured output); ``proposed_tools``
    # is the validated, lane-assigned subset. Keeping both makes a rejected
    # call visible in the state without ever being executed.
    llm_tool_proposal: list[dict[str, Any]] = Field(default_factory=list)
    proposed_tools: list[ToolCall] = Field(default_factory=list)
    tool_results: list[ToolExecution] = Field(default_factory=list)
    pending_approvals: list[ApprovalRecord] = Field(default_factory=list)

    # LLM phase. ``llm_response`` is the raw generated text and never carries
    # structured data; the validated answer lives in ``final_response``.
    llm_response: str | None = None
    llm_citations: list[UUID] = Field(default_factory=list)
    final_response: FinalResponse | None = None

    # Security
    security_flags: list[SecurityFlag] = Field(default_factory=list)
    prompt_injection_detected: bool = False
    evidence_quarantined: list[UUID] = Field(default_factory=list)
    answer_safety: dict[str, Any] = Field(default_factory=dict)

    # Control
    turn_count: int = 0
    max_turns: int = 10
    requires_human: bool = False
    escalation_reason: str | None = None
    escalated: bool = False
    has_pending_approvals: bool = False

    # Checkpointing
    checkpoint_id: str | None = None

    # Metadata
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def model_copy(self, *, update: dict[str, Any] | None = None, **kwargs: Any) -> AgentState:
        """Create a copy with updated fields and refreshed timestamp."""
        data = self.model_dump()
        if update:
            data.update(update)
        data["updated_at"] = datetime.now(UTC)
        return AgentState(**data, **kwargs)


class AgentGraphState(TypedDict, total=False):
    """LangGraph channel schema.

    Every key is a last-write-wins channel. Parallel branches write disjoint
    keys (read lane -> tool_results; approval lane -> pending_approvals/
    security_flags), so no reducer is required. Using a TypedDict instead of a
    bare ``dict`` prevents LangGraph from treating the whole state as one
    channel (which would overwrite all keys on every node update).
    """

    conversation_id: str
    tenant_id: str
    actor_id: str
    user_message: str
    user_language: str
    conversation_history: list[dict[str, Any]]
    retrieved_chunks: list[dict[str, Any]]
    retrieval_metadata: dict[str, Any]
    llm_tool_proposal: list[dict[str, Any]]
    proposed_tools: list[dict[str, Any]]
    tool_results: list[dict[str, Any]]
    pending_approvals: list[dict[str, Any]]
    llm_response: str | None
    llm_citations: list[Any]
    final_response: dict[str, Any] | None
    security_flags: list[dict[str, Any]]
    prompt_injection_detected: bool
    evidence_quarantined: list[str]
    answer_safety: dict[str, Any]
    turn_count: int
    max_turns: int
    requires_human: bool
    escalation_reason: str | None
    escalated: bool
    has_pending_approvals: bool
    created_at: str
    updated_at: str


__all__ = [
    "AgentGraphState",
    "AgentState",
    "ToolCall",
    "ToolCallProposal",
    "ToolCallProposalSchema",
    "ToolExecution",
    "RetrievedChunkRef",
    "ApprovalRecord",
    "FinalResponse",
    "SecurityFlag",
]