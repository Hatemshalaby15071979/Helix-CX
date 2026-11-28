"""Registry of embedding models that have produced vectors in this database.

A vector is only meaningful together with the model and version that produced
it. This table records every contract the system has accepted, so a model
change is visible rather than silent: if the provider starts reporting a new
version or dimensionality, the old row is deactivated and a new one is created,
and the reindex job can select the chunks that are stale.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class EmbeddingModel(Base):
    """One measured (model, version, dimension) contract."""

    __tablename__ = "embedding_models"

    __table_args__ = (
        UniqueConstraint(
            "model_name",
            "provider_version",
            "dimensions",
            name="uq_embedding_models_identity",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    model_name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    family: Mapped[str | None] = mapped_column(String(100), nullable=True)
    parameter_size: Mapped[str | None] = mapped_column(String(50), nullable=True)
    quantization: Mapped[str | None] = mapped_column(String(50), nullable=True)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False
    )

    @property
    def identity(self) -> str:
        return f"{self.model_name}@{self.provider_version or 'unknown'}/{self.dimensions}"
