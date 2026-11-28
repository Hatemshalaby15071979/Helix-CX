"""Model identity tracking and change detection.

The registry answers three questions:

1. Which embedding contract is active right now?
2. Has the provider silently changed version or dimensionality since the last
   vectors were written?
3. How many stored chunks are stale and need re-embedding?

It never changes the configured model. A change is *recorded*, and reindexing
is left to an explicit operator action, as the directive requires.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import DocumentChunk
from app.models.embedding_model import EmbeddingModel
from app.services.embeddings import ProviderContract


@dataclass(frozen=True)
class ModelChange:
    """Outcome of registering a provider contract."""

    record: EmbeddingModel
    changed: bool
    reason: str | None = None

    @property
    def requires_reindex(self) -> bool:
        return self.changed


async def active_model(session: AsyncSession, model_name: str) -> EmbeddingModel | None:
    return (
        await session.execute(
            select(EmbeddingModel).where(
                EmbeddingModel.model_name == model_name,
                EmbeddingModel.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()


async def register_contract(session: AsyncSession, contract: ProviderContract) -> ModelChange:
    """Record ``contract``; deactivate any previous contract for the same model.

    Registering the same (name, version, dimensions) twice is a no-op apart from
    refreshing ``last_seen_at``. A different version or dimensionality creates a
    new active row and deactivates the old one.
    """
    now = datetime.now(UTC)
    active = list(
        (
            await session.execute(
                select(EmbeddingModel).where(
                    EmbeddingModel.model_name == contract.model,
                    EmbeddingModel.is_active.is_(True),
                )
            )
        ).scalars()
    )

    for record in active:
        if record.dimensions == contract.dimensions and (record.provider_version or None) == (
            contract.provider_version or None
        ):
            record.last_seen_at = now
            await session.commit()
            return ModelChange(record=record, changed=False)

    if active:
        if any(record.dimensions != contract.dimensions for record in active):
            reason = "dimensions changed"
        else:
            reason = "provider version changed"
    else:
        reason = "first registration"

    for record in active:
        record.is_active = False

    new_record = EmbeddingModel(
        model_name=contract.model,
        family=contract.family,
        parameter_size=contract.parameter_size,
        quantization=contract.quantization,
        dimensions=contract.dimensions,
        provider_version=contract.provider_version,
        is_active=True,
        created_at=now,
        last_seen_at=now,
    )
    session.add(new_record)
    await session.commit()
    return ModelChange(record=new_record, changed=True, reason=reason)


async def stale_chunk_count(
    session: AsyncSession, record: EmbeddingModel, *, tenant_id: uuid.UUID | None = None
) -> int:
    """Count chunks whose embedding provenance differs from ``record``."""
    query = (
        select(func.count())
        .select_from(DocumentChunk)
        .where(
            (DocumentChunk.embedding_model != record.model_name)
            | (DocumentChunk.embedding_model_version != record.provider_version)
            | (DocumentChunk.embedding_dimensions != record.dimensions)
        )
    )
    if tenant_id is not None:
        query = query.where(DocumentChunk.tenant_id == tenant_id)
    return int((await session.scalar(query)) or 0)
