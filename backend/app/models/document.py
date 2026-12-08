"""Document and DocumentChunk models with pgvector embeddings."""

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class DocumentType(StrEnum):
    """Document types."""

    ARTICLE = "article"
    FAQ = "faq"
    MANUAL = "manual"
    POLICY = "policy"
    PROCEDURE = "procedure"
    EMAIL_TEMPLATE = "email_template"
    REPORT = "report"


class DocumentSource(StrEnum):
    """Document sources."""

    UPLOADED = "uploaded"
    CRAWLED = "crawled"
    GENERATED = "generated"
    MANUAL = "manual"


class DocumentLanguage(StrEnum):
    """Document languages."""

    ARABIC = "ar"
    ENGLISH = "en"
    MIXED = "mixed"


class DocumentStatus(StrEnum):
    """Document status."""

    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"
    DELETED = "deleted"


class IngestionStatus(StrEnum):
    """Lifecycle of a document through the ingestion pipeline.

    The order is the only legal forward order. ``FAILED`` is reachable from
    every stage and is terminal until an explicit reprocess.
    """

    RECEIVED = "received"
    VALIDATED = "validated"
    EXTRACTED = "extracted"
    NORMALIZED = "normalized"
    CHUNKED = "chunked"
    EMBEDDED = "embedded"
    INDEXED = "indexed"
    PUBLISHED = "published"
    FAILED = "failed"

    @property
    def is_terminal(self) -> bool:
        return self in {IngestionStatus.PUBLISHED, IngestionStatus.FAILED}


class Document(Base):
    """Document model with Arabic-specific fields and RAG embedding."""

    __tablename__ = "documents"

    __table_args__ = (
        Index("ix_documents_tenant_status", "tenant_id", "status"),
        Index("ix_documents_tenant_ingestion", "tenant_id", "ingestion_status"),
        Index("ix_documents_tenant_content_hash", "tenant_id", "content_hash"),
        Index("ix_documents_tenant_effective", "tenant_id", "effective_from", "effective_to"),
        UniqueConstraint("tenant_id", "storage_key", name="uq_documents_tenant_storage_key"),
        UniqueConstraint("tenant_id", "id", name="uq_documents_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["users.tenant_id", "users.id"],
            name="fk_documents_tenant_created_by",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "previous_version_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_documents_tenant_previous_version_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "superseded_by_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_documents_tenant_superseded_by_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )

    # Document info
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    title_ar: Mapped[str | None] = mapped_column(String(500), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_ar: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_en: Mapped[str | None] = mapped_column(Text, nullable=True)

    # RAG embedding. 768 is the measured output of nomic-embed-text:latest.
    embedding: Mapped[Any | None] = mapped_column(Vector(768), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    embedding_model_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Document metadata
    type: Mapped[str] = mapped_column(String(50), default=DocumentType.ARTICLE)
    source: Mapped[str] = mapped_column(String(50), default=DocumentSource.UPLOADED)
    language: Mapped[str] = mapped_column(String(10), default=DocumentLanguage.MIXED)
    status: Mapped[str] = mapped_column(String(20), default=DocumentStatus.PUBLISHED)
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # File info
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_type: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Ingestion pipeline. The raw upload is never stored under a client-supplied
    # name; ``storage_key`` is generated server-side.
    ingestion_status: Mapped[str] = mapped_column(
        String(20),
        default=IngestionStatus.RECEIVED,
        server_default=IngestionStatus.RECEIVED.value,
        nullable=False,
    )
    storage_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_stage: Mapped[str | None] = mapped_column(String(20), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)

    # Version chain. A new version is a new row pointing at the previous one;
    # the old row is archived rather than overwritten, so citations to a
    # published version keep resolving.
    previous_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    # Metadata and tags
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    categories: Mapped[list[str]] = mapped_column(JSON, default=list)
    custom_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)

    # Author and revision tracking
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Temporal validity. A document is usable for a current-policy question only
    # while ``now`` falls inside [effective_from, effective_to). ``effective_to``
    # is set when the document is superseded, so the two mechanisms agree.
    # ``superseded_by_id`` is the forward link of the version chain, which
    # ``previous_version_id`` only records backwards.
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    # Relationships
    tenant = relationship("Tenant", back_populates="documents")
    chunks = relationship("DocumentChunk", back_populates="document", cascade="all, delete-orphan")
    creator = relationship("User", foreign_keys=[created_by])
    previous_version = relationship(
        "Document", remote_side=[id], foreign_keys=[previous_version_id]
    )
    superseded_by = relationship("Document", remote_side=[id], foreign_keys=[superseded_by_id])

    @property
    def display_title(self) -> str:
        """Get the appropriate title based on language preference."""
        if self.title_ar and self.language == DocumentLanguage.ARABIC:
            return self.title_ar
        return self.title


class DocumentChunk(Base):
    """Document chunk for RAG retrieval."""

    __tablename__ = "document_chunks"

    __table_args__ = (
        Index("ix_document_chunks_document_index", "document_id", "chunk_index"),
        Index("ix_document_chunks_tenant", "tenant_id"),
        Index("ix_document_chunks_tenant_document", "tenant_id", "document_id"),
        UniqueConstraint("document_id", "chunk_index", name="uq_document_chunks_document_index"),
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_document_chunks_tenant_document_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    # Denormalised so a vector query filters by tenant without a join. Retrieval
    # must never rely on filtering after the fact.
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )
    document_version: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )

    # Chunk content
    text: Mapped[str] = mapped_column(Text, nullable=False)
    text_ar: Mapped[str | None] = mapped_column(Text, nullable=True)
    text_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    normalized_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    similarity_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # RAG embedding (matches document embedding dimensions)
    embedding: Mapped[Any | None] = mapped_column(Vector(768), nullable=True)

    # Chunk metadata
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_size: Mapped[int] = mapped_column(Integer, default=512)
    overlap_size: Mapped[int] = mapped_column(Integer, default=64)

    # Position info
    start_char: Mapped[int] = mapped_column(Integer, default=0)
    end_char: Mapped[int] = mapped_column(Integer, default=0)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_location: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Processing info
    is_embedded: Mapped[bool] = mapped_column(Boolean, default=False)
    embedding_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    embedding_model_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    embedding_dimensions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    # Relationships
    document = relationship("Document", back_populates="chunks")

    def to_dict(self) -> dict:
        """Convert model to dictionary for API response."""
        result = {}
        for key, value in self.__dict__.items():
            if not key.startswith("_"):
                if key == "custom_metadata":
                    # Rename back to 'metadata' for API consistency
                    result["metadata"] = value
                elif hasattr(value, "isoformat"):
                    result[key] = value.isoformat()
                elif key == "id":
                    result[key] = str(value)
                else:
                    result[key] = value
        return result
