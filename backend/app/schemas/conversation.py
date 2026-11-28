"""Conversation and message request/response models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SenderOrigin = Literal["customer", "agent", "supervisor"]


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    channel: str = Field(default="chat", max_length=50)
    language: str = Field(default="ar", max_length=10)
    customer_id: uuid.UUID | None = None
    priority: str = Field(default="normal", max_length=20)
    tags: list[str] = Field(default_factory=list)
    context: dict[str, Any] = Field(default_factory=dict)


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: str | None = Field(default=None, max_length=20)
    agent_id: uuid.UUID | None = None
    priority: str | None = Field(default=None, max_length=20)
    summary: str | None = None
    tags: list[str] | None = None
    escalation_reason: str | None = None


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    customer_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    channel: str
    language: str
    status: str
    priority: str
    summary: str | None
    escalation_reason: str | None
    transferred_to: uuid.UUID | None
    tags: list[str]
    started_at: datetime
    ended_at: datetime | None
    created_at: datetime
    updated_at: datetime


class MessageCreate(BaseModel):
    """An inbound human message.

    ``sender_type`` is restricted to human origins. An ``ai`` or ``system``
    message can only be created by the server, never by a client.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    content: str = Field(min_length=1, max_length=20000)
    sender_type: SenderOrigin = "customer"


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    sender_id: uuid.UUID | None
    sender_type: str
    content: str
    content_type: str
    language: str
    timestamp: datetime
    ai_used: bool
    ai_model: str | None
    ai_response_time_ms: int | None
    custom_metadata: dict[str, Any]


class AnswerRead(BaseModel):
    """Typed outcome of one AI response attempt."""

    status: str
    answer: str | None
    reason: str | None
    conversation_id: uuid.UUID
    user_message_id: uuid.UUID
    ai_message_id: uuid.UUID | None
    citations: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: int


class TransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_user_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=500)
