"""Document request/response models."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _DocumentFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=500)
    title_ar: str | None = Field(default=None, max_length=500)
    content: str = Field(min_length=1)
    content_ar: str | None = None
    content_en: str | None = None
    type: str = Field(default="article", max_length=50)
    source: str = Field(default="uploaded", max_length=50)
    language: str = Field(default="mixed", max_length=10)
    status: str = Field(default="published", max_length=20)
    url: str | None = Field(default=None, max_length=500)
    file_name: str | None = Field(default=None, max_length=255)
    file_size: int | None = Field(default=None, ge=0)
    file_type: str | None = Field(default=None, max_length=50)
    tags: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    custom_metadata: dict[str, Any] = Field(default_factory=dict)


class DocumentCreate(_DocumentFields):
    """Payload for creating a knowledge-base document."""


class DocumentUpdate(BaseModel):
    """Partial update of a document's editable fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=500)
    title_ar: str | None = Field(default=None, max_length=500)
    content: str | None = Field(default=None, min_length=1)
    content_ar: str | None = None
    content_en: str | None = None
    type: str | None = Field(default=None, max_length=50)
    language: str | None = Field(default=None, max_length=10)
    status: str | None = Field(default=None, max_length=20)
    url: str | None = Field(default=None, max_length=500)
    tags: list[str] | None = None
    categories: list[str] | None = None
    custom_metadata: dict[str, Any] | None = None


class DocumentRead(BaseModel):
    """Document as returned to a client. The embedding vector is not exposed."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    title: str
    title_ar: str | None
    content: str
    content_ar: str | None
    content_en: str | None
    type: str
    source: str
    language: str
    status: str
    url: str | None
    file_name: str | None
    file_size: int | None
    file_type: str | None
    tags: list[str]
    categories: list[str]
    version: int
    ingestion_status: str
    chunk_count: int
    mime_type: str | None
    page_count: int | None
    failure_stage: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None
    effective_from: datetime | None = None
    effective_to: datetime | None = None
    superseded_by_id: uuid.UUID | None = None


class RetrievalRequest(BaseModel):
    """Hybrid retrieval query."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=8, ge=1, le=50)
    language: str | None = Field(default=None, max_length=10)
    document_ids: list[uuid.UUID] = Field(default_factory=list)
    as_of: datetime | None = None


class CitationRead(BaseModel):
    document_id: uuid.UUID
    document_title: str
    document_version: int
    chunk_id: uuid.UUID
    source_location: str | None
    page_number: int | None
    excerpt: str
    effective_from: datetime | None = None
    effective_to: datetime | None = None


class RetrievalResponse(BaseModel):
    query: str
    normalized_query: str
    chunks: list[dict]
    citations: list[CitationRead]
    sufficient_evidence: bool
    evidence_reason: str
    evidence_outcome: str = ""
    evidence_signals: dict = {}
    candidates: int
