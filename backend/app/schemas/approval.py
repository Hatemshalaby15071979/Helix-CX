"""Approval request/response models."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ApprovalStatusValue(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class ApprovalDecisionValue(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class ApprovalCreate(BaseModel):
    """A request to perform an action that needs human authorisation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action_type: str = Field(min_length=1, max_length=100)
    action_description: str = Field(min_length=1)
    action_details: dict[str, Any] = Field(default_factory=dict)
    priority: str = Field(default="normal", max_length=20)
    expires_in_seconds: int | None = Field(default=None, gt=0)


class ApprovalDecision(BaseModel):
    """A supervisor's verdict on a pending request."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: ApprovalDecisionValue
    notes: str | None = Field(default=None, max_length=2000)


class ApprovalActionCreate(BaseModel):
    """A proposal to run one concrete tool action, bound by its payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tool_name: str = Field(min_length=1, max_length=100)
    parameters: dict[str, Any] = Field(default_factory=dict)
    description: str = Field(min_length=1, max_length=2000)
    priority: str = Field(default="normal", max_length=20)
    ttl_seconds: int | None = Field(default=None, ge=60, le=604800)


class ApprovalExecutionRead(BaseModel):
    """The outcome of an approval-bound execution."""

    approval_id: uuid.UUID
    tool_name: str
    interaction_id: uuid.UUID
    executed_at: datetime
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class ApprovalRead(BaseModel):
    """Approval as returned to a client."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    requester_id: uuid.UUID
    approver_id: uuid.UUID | None
    action_type: str
    action_description: str
    status: str
    priority: str
    requested_at: datetime
    approved_at: datetime | None
    approver_notes: str | None
    is_escalated: bool
    escalation_level: int
    tool_name: str | None = None
    expires_at: datetime | None = None
    executed_at: datetime | None = None
    execution_interaction_id: uuid.UUID | None = None
