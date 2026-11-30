"""Typed multi-agent task and result contracts (P4.3.1).

All identifiers are server-owned; agents may only reference them, never invent
them. Generated summaries and factual evidence live in separate fields, and
structured errors carry stable codes only (no raw exceptions or reasoning).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class AgentRole(StrEnum):
    SUPERVISOR = "supervisor"
    CUSTOMER_SUPPORT = "customer_support"
    CRM = "crm"
    KNOWLEDGE = "knowledge"
    ESCALATION = "escalation"


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskLifecycleState(StrEnum):
    """Persistent specialist task lifecycle (P4.4.5)."""

    PENDING = "pending"
    READY = "ready"
    PROCESSING = "processing"
    COMPLETED = "completed"
    PARTIAL = "partial"
    RETRY = "retry"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


TERMINAL_LIFECYCLE_STATES = frozenset(
    {
        TaskLifecycleState.COMPLETED,
        TaskLifecycleState.PARTIAL,
        TaskLifecycleState.FAILED,
        TaskLifecycleState.CANCELLED,
        TaskLifecycleState.EXPIRED,
    }
)


class FailurePolicy(StrEnum):
    REQUIRED = "required"
    OPTIONAL = "optional"
    RETRYABLE = "retryable"


class AgentErrorCode(StrEnum):
    INVALID_TASK = "invalid_task"
    UNAUTHORIZED = "unauthorized"
    TOOL_DENIED = "tool_denied"
    NO_EVIDENCE = "no_evidence"
    PROVIDER_ERROR = "provider_error"
    TIMEOUT = "timeout"
    CONFLICT = "conflict"
    ESCALATION_REQUIRED = "escalation_required"


class EvidenceRef(BaseModel):
    """A factual evidence reference (never a generated claim)."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    excerpt: str
    score: float = 0.0
    language: str = "ar"


class AgentError(BaseModel):
    code: AgentErrorCode
    detail: str = Field(max_length=200)


class AgentTask(BaseModel):
    """A bounded delegation from the Supervisor to a specialist."""

    task_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    parent_execution_id: uuid.UUID
    conversation_id: uuid.UUID
    tenant_id: uuid.UUID
    requester_id: uuid.UUID
    assigned_agent: AgentRole
    intent: str = Field(min_length=1, max_length=64)
    validated_input: dict[str, Any] = Field(default_factory=dict)
    approved_capabilities: frozenset[str] = Field(default_factory=frozenset)
    max_steps: int = Field(default=4, ge=1, le=16)
    deadline_seconds: int = Field(default=30, ge=1, le=300)
    status: TaskStatus = TaskStatus.PENDING
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    # --- Dependency-aware scheduling (P4.4.2) ---
    depends_on: tuple[uuid.UUID, ...] = Field(default_factory=tuple)
    requires_outputs: tuple[uuid.UUID, ...] = Field(default_factory=tuple)
    optional: bool = False
    priority: int = Field(default=0, ge=-10, le=10)
    max_attempts: int = Field(default=2, ge=1, le=5)
    failure_policy: FailurePolicy = FailurePolicy.REQUIRED

    # --- Persistent lifecycle (P4.4.5) ---
    lifecycle_state: TaskLifecycleState = TaskLifecycleState.PENDING
    attempts: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None
    last_error_code: str | None = None

    def is_read_only(self) -> bool:
        """Only READ-oriented specialists may run in parallel."""
        return self.assigned_agent in {
            AgentRole.KNOWLEDGE,
            AgentRole.CRM,
            AgentRole.CUSTOMER_SUPPORT,
        }

    def signature(self) -> tuple[str, str, str]:
        """Loop-detection key: agent + intent + deterministic input digest."""
        import hashlib
        import json

        digest = hashlib.sha256(
            json.dumps(self.validated_input, sort_keys=True, default=str).encode()
        ).hexdigest()
        return (str(self.assigned_agent), self.intent, digest)


class AgentResult(BaseModel):
    """Structured specialist result consumed by the Supervisor."""

    agent: AgentRole
    task_id: uuid.UUID
    status: TaskStatus
    summary: str = Field(default="", max_length=4000)  # generated text, not evidence
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    citation_refs: list[uuid.UUID] = Field(default_factory=list)
    tool_refs: list[uuid.UUID] = Field(default_factory=list)
    approval_refs: list[uuid.UUID] = Field(default_factory=list)
    requires_escalation: bool = False
    escalation_reason: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    error: AgentError | None = None
    completed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SupervisorPlan(BaseModel):
    """Server-validated routing plan produced from an intent proposal."""

    intent: str
    language: str = "ar"
    tasks: list[AgentTask] = Field(default_factory=list, max_length=4)
    requires_escalation: bool = False
    reason: str | None = None
    execution_budget_seconds: int = Field(default=120, ge=1, le=600)


class ArbitrationResult(BaseModel):
    """Deterministic consolidation of specialist results (P4.4.4)."""

    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    citation_refs: list[uuid.UUID] = Field(default_factory=list)
    tool_refs: list[uuid.UUID] = Field(default_factory=list)
    unresolved_conflicts: list[str] = Field(default_factory=list)
    missing_required: list[uuid.UUID] = Field(default_factory=list)
    suppressed_flags: list[str] = Field(default_factory=list)
    summaries: list[str] = Field(default_factory=list)  # generated text only
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


__all__ = [
    "AgentRole",
    "TaskStatus",
    "AgentErrorCode",
    "EvidenceRef",
    "AgentError",
    "AgentTask",
    "AgentResult",
    "SupervisorPlan",
    "TaskLifecycleState",
    "TERMINAL_LIFECYCLE_STATES",
    "FailurePolicy",
    "ArbitrationResult",
]
