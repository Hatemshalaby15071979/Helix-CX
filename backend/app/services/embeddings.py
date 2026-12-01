"""Embedding provider client with an enforced output contract.

The contract is measured, not assumed: :meth:`OllamaEmbeddingClient.probe`
queries the provider and returns its real dimensionality, and every vector is
validated before it can reach the database.

Invariants enforced here:

* a vector's length must equal ``EMBEDDING_DIMENSIONS`` (no truncation, no padding);
* every component must be finite;
* a non-normalised vector is normalised *explicitly* and reported as such —
  the caller can always tell whether a transformation happened;
* the model name and version are attached to every result so the row that
  stores the vector can record what produced it.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import httpx

from app.core.config import settings


class EmbeddingError(Exception):
    """Base class for embedding failures."""


class EmbeddingProviderError(EmbeddingError):
    """The provider is unreachable or returned an unusable response."""


class EmbeddingDimensionError(EmbeddingError):
    """A vector does not match the configured dimensionality."""


class EmbeddingInputError(EmbeddingError):
    """Input text is empty or otherwise invalid."""


@dataclass(frozen=True)
class ProviderContract:
    """Measured facts about the provider's output."""

    model: str
    dimensions: int
    family: str | None = None
    parameter_size: str | None = None
    quantization: str | None = None
    context_length: int | None = None
    provider_version: str | None = None

    def as_dict(self) -> dict:
        return {
            "model": self.model,
            "dimensions": self.dimensions,
            "family": self.family,
            "parameter_size": self.parameter_size,
            "quantization": self.quantization,
            "context_length": self.context_length,
            "provider_version": self.provider_version,
        }


@dataclass(frozen=True)
class EmbeddingResult:
    """Validated embeddings plus provenance."""

    vectors: list[list[float]]
    model: str
    dimensions: int
    normalised_by_client: bool = False
    contract: ProviderContract | None = field(default=None, compare=False)


class OllamaEmbeddingClient:
    """Minimal Ollama embedding client with contract validation."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        dimensions: int | None = None,
        timeout: float | None = None,
        batch_size: int | None = None,
        tolerance: float | None = None,
    ) -> None:
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model = model or settings.EMBEDDING_MODEL
        self.dimensions = dimensions or settings.EMBEDDING_DIMENSIONS
        self.timeout = timeout or settings.EMBEDDING_TIMEOUT_SECONDS
        self.batch_size = batch_size or settings.EMBEDDING_BATCH_SIZE
        self.tolerance = tolerance if tolerance is not None else settings.EMBEDDING_NORM_TOLERANCE

    # ------------------------------------------------------------------ probe

    async def probe(self) -> ProviderContract:
        """Ask the provider what it actually emits. Raises if it disagrees."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                version = (await client.get(f"{self.base_url}/api/version")).json()
                show = (
                    await client.post(f"{self.base_url}/api/show", json={"model": self.model})
                ).json()
                sample = (
                    await client.post(
                        f"{self.base_url}/api/embed",
                        json={"model": self.model, "input": "dimension probe"},
                    )
                ).json()
        except httpx.HTTPError as exc:
            raise EmbeddingProviderError(
                f"embedding provider unreachable at {self.base_url}: {exc}"
            ) from exc
        except ValueError as exc:
            raise EmbeddingProviderError(
                f"embedding provider returned non-JSON at {self.base_url}: {exc}"
            ) from exc

        try:
            measured = len(sample["embeddings"][0])
        except (KeyError, IndexError, TypeError) as exc:
            raise EmbeddingProviderError("provider response did not contain embeddings[0]") from exc

        details = show.get("details") or {}
        info = show.get("model_info") or {}
        contract = ProviderContract(
            model=self.model,
            dimensions=measured,
            family=details.get("family"),
            parameter_size=details.get("parameter_size"),
            quantization=details.get("quantization_level"),
            context_length=next((v for k, v in info.items() if k.endswith("context_length")), None),
            provider_version=version.get("version"),
        )
        self.assert_contract(contract)
        return contract

    def assert_contract(self, contract: ProviderContract) -> None:
        """Fail loudly when the provider and the schema disagree."""
        if contract.dimensions != self.dimensions:
            raise EmbeddingDimensionError(
                "embedding dimension mismatch: model "
                f"'{contract.model}' emits {contract.dimensions} dimensions but the "
                f"schema is configured for {self.dimensions}. Refusing to truncate or "
                "pad. Either set EMBEDDING_DIMENSIONS="
                f"{contract.dimensions} and migrate every vector column, or change "
                "EMBEDDING_MODEL to a model that emits "
                f"{self.dimensions} dimensions."
            )

    # ------------------------------------------------------------------ embed

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        """Embed texts in batches, validating every vector."""
        cleaned = [self._validate_input(t) for t in texts]
        if not cleaned:
            return EmbeddingResult(vectors=[], model=self.model, dimensions=self.dimensions)

        vectors: list[list[float]] = []
        normalised = False
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for start in range(0, len(cleaned), self.batch_size):
                batch = cleaned[start : start + self.batch_size]
                try:
                    from app.observability.metrics import EMBEDDING_LATENCY, PROVIDER_LATENCY
                    from app.resilience.circuit_breaker import get_breaker
                    from app.resilience.retry import with_retry

                    async def _call(batch=batch):
                        with PROVIDER_LATENCY.labels(provider="ollama", operation="embed").time():
                            with EMBEDDING_LATENCY.time():
                                return await client.post(
                                    f"{self.base_url}/api/embed",
                                    json={"model": self.model, "input": batch},
                                )

                    response = await get_breaker("ollama").call(
                        lambda: with_retry(_call, idempotent=True)
                    )
                    response.raise_for_status()
                    payload = response.json()
                except httpx.HTTPError as exc:
                    raise EmbeddingProviderError(f"embedding request failed: {exc}") from exc
                except ValueError as exc:
                    raise EmbeddingProviderError(f"embedding response was not JSON: {exc}") from exc

                batch_vectors = payload.get("embeddings")
                if not isinstance(batch_vectors, list) or len(batch_vectors) != len(batch):
                    raise EmbeddingProviderError(
                        "provider returned "
                        f"{len(batch_vectors) if isinstance(batch_vectors, list) else 'no'} "
                        f"vectors for {len(batch)} inputs"
                    )
                for vector in batch_vectors:
                    clean, was_normalised = self._validate_vector(vector)
                    vectors.append(clean)
                    normalised = normalised or was_normalised

        return EmbeddingResult(
            vectors=vectors,
            model=self.model,
            dimensions=self.dimensions,
            normalised_by_client=normalised,
        )

    # ------------------------------------------------------------- validation

    @staticmethod
    def _validate_input(text: str) -> str:
        if not isinstance(text, str):
            raise EmbeddingInputError(f"expected str, got {type(text).__name__}")
        if not text.strip():
            raise EmbeddingInputError("cannot embed empty text")
        return text

    def _validate_vector(self, vector: Iterable[float]) -> tuple[list[float], bool]:
        values = list(vector)
        if len(values) != self.dimensions:
            raise EmbeddingDimensionError(
                f"provider returned a {len(values)}-dimensional vector; "
                f"the contract requires {self.dimensions}. Refusing to truncate or pad."
            )
        try:
            floats = [float(v) for v in values]
        except (TypeError, ValueError) as exc:
            raise EmbeddingDimensionError(f"vector contained a non-numeric value: {exc}") from exc
        if not all(math.isfinite(v) for v in floats):
            raise EmbeddingDimensionError("vector contained NaN or infinity")

        norm = math.sqrt(sum(v * v for v in floats))
        if norm == 0.0:
            raise EmbeddingDimensionError("vector has zero magnitude and cannot be normalised")

        if abs(norm - 1.0) <= self.tolerance:
            return floats, False

        normalised = [v / norm for v in floats]
        return normalised, True


def get_embedding_client() -> OllamaEmbeddingClient:
    """Factory used by request handlers and scripts."""
    return OllamaEmbeddingClient()


def assert_schema_matches(dimensions: int) -> None:
    """Guard used at startup and in tests: schema and settings must agree."""
    if dimensions != settings.EMBEDDING_DIMENSIONS:
        raise EmbeddingDimensionError(
            f"schema vector columns are {dimensions}-dimensional but "
            f"EMBEDDING_DIMENSIONS={settings.EMBEDDING_DIMENSIONS}"
        )


async def read_schema_embedding_dimensions(
    engine=None,
) -> list[tuple[str, str, int]] | None:
    """Return ``(table, column, dimensions)`` for every pgvector column.

    ``None`` means the database is not PostgreSQL, where there is no vector
    catalog to inspect.
    """
    from sqlalchemy import text

    from app.db import engine as default_engine

    bind = engine or default_engine
    query = text(
        """
        SELECT c.relname AS table_name,
               a.attname AS column_name,
               a.atttypmod AS dimensions
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_type t ON t.oid = a.atttypid
        WHERE t.typname = 'vector'
          AND a.attnum > 0
          AND NOT a.attisdropped
          AND c.relkind = 'r'
          AND n.nspname NOT IN ('pg_catalog', 'information_schema')
        ORDER BY c.relname, a.attname
        """
    )
    async with bind.connect() as conn:
        if conn.dialect.name != "postgresql":
            return None
        rows = (await conn.execute(query)).all()
    return [(str(table), str(column), int(dimensions)) for table, column, dimensions in rows]


async def assert_live_schema_matches(expected_dimensions: int, *, engine=None) -> None:
    """Compare the live pgvector column dimensions to the configured value."""
    columns = await read_schema_embedding_dimensions(engine)
    if columns is None:
        # Non-PostgreSQL deployments (e.g. SQLite tests) have no vector catalog.
        return
    if not columns:
        raise EmbeddingDimensionError(
            "no pgvector 'vector' columns found in the database; cannot verify "
            f"EMBEDDING_DIMENSIONS={expected_dimensions} against the schema"
        )
    untyped = [(table, column) for table, column, dimensions in columns if dimensions <= 0]
    if untyped:
        detail = ", ".join(f"{table}.{column}" for table, column in untyped)
        raise EmbeddingDimensionError(
            f"pgvector columns without a declared dimension: {detail}; declare vector(n)"
        )
    mismatched = [
        (table, column, dimensions)
        for table, column, dimensions in columns
        if dimensions != expected_dimensions
    ]
    if mismatched:
        detail = ", ".join(
            f"{table}.{column}={dimensions}" for table, column, dimensions in mismatched
        )
        raise EmbeddingDimensionError(
            "schema embedding dimension mismatch: "
            f"EMBEDDING_DIMENSIONS={expected_dimensions} but columns are {detail}"
        )
