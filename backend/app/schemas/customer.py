"""Customer request/response models."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# Validated without pydantic's optional ``email-validator`` extra so that the
# package has no runtime dependency beyond pydantic itself. This is a
# boundary check, not RFC 5322 conformance.
EmailAddress = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        max_length=255,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    ),
]


class _CustomerFields(BaseModel):
    """Fields a client may set. Mirrors the columns, never the ownership."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, max_length=255)
    business_name: str | None = Field(default=None, max_length=255)
    email: EmailAddress | None = None
    phone: str | None = Field(default=None, max_length=50)
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    customer_type: str = Field(default="individual", max_length=50)
    industry: str | None = Field(default=None, max_length=100)
    loyalty_tier: str | None = Field(default=None, max_length=50)
    preferred_language: str = Field(default="ar", max_length=10)
    preferred_channel: str = Field(default="chat", max_length=50)
    time_zone: str | None = Field(default=None, max_length=50)
    status: str = Field(default="active", max_length=20)
    tags: list[str] = Field(default_factory=list)
    custom_metadata: dict[str, Any] = Field(default_factory=dict)


class CustomerCreate(_CustomerFields):
    """Payload for creating a customer."""


class CustomerUpdate(BaseModel):
    """Partial update. Absent fields are left untouched."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, max_length=255)
    business_name: str | None = Field(default=None, max_length=255)
    email: EmailAddress | None = None
    phone: str | None = Field(default=None, max_length=50)
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    customer_type: str | None = Field(default=None, max_length=50)
    industry: str | None = Field(default=None, max_length=100)
    loyalty_tier: str | None = Field(default=None, max_length=50)
    preferred_language: str | None = Field(default=None, max_length=10)
    preferred_channel: str | None = Field(default=None, max_length=50)
    time_zone: str | None = Field(default=None, max_length=50)
    status: str | None = Field(default=None, max_length=20)
    tags: list[str] | None = None
    custom_metadata: dict[str, Any] | None = None


class CustomerRead(BaseModel):
    """Customer as returned to a client. Never includes the embedding vector."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str | None
    business_name: str | None
    email: str | None
    phone: str | None
    first_name: str | None
    last_name: str | None
    customer_type: str
    industry: str | None
    loyalty_tier: str | None
    preferred_language: str
    preferred_channel: str
    time_zone: str | None
    status: str
    tags: list[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime
