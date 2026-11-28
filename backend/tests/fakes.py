"""Deterministic test doubles for external providers.

These are used only by tests. They never run in the application: production
code resolves the real Ollama client through ``get_embedder``.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence

from app.services.arabic import content_tokens
from app.services.chat import ChatProviderError
from app.services.embeddings import (
    EmbeddingDimensionError,
    EmbeddingProviderError,
    EmbeddingResult,
)

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


class DeterministicEmbedder:
    """Produces stable, unit-length vectors derived from the input text.

    The same text always yields the same vector, so ranking tests are
    reproducible, and semantically identical normalised text yields the same
    vector, which lets ingestion tests assert that normalisation happened.
    """

    def __init__(self, dimensions: int = 768, model: str = "deterministic-test") -> None:
        self.dimensions = dimensions
        self.model = model
        self.model_version = f"{model}/1"

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            raw = [((digest[i % len(digest)] / 255.0) - 0.5) for i in range(self.dimensions)]
            norm = math.sqrt(sum(v * v for v in raw)) or 1.0
            vectors.append([v / norm for v in raw])
        return EmbeddingResult(
            vectors=vectors,
            model=self.model,
            dimensions=self.dimensions,
        )


class BagOfWordsEmbedder:
    """Hashed bag-of-words vectors, so cosine similarity tracks shared words.

    ``DeterministicEmbedder`` produces arbitrary vectors: two texts that say the
    same thing are as far apart as two unrelated ones. That is fine for testing
    that a vector was stored, but it cannot exercise the answerability gate,
    which requires the vector score to corroborate lexical coverage. This double
    hashes each content token into one dimension, so overlapping text yields a
    high cosine similarity and disjoint text yields ~0.
    """

    def __init__(self, dimensions: int = 768, model: str = "bow-test") -> None:
        self.dimensions = dimensions
        self.model = model
        self.model_version = f"{model}/1"

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        vectors: list[list[float]] = []
        for text in texts:
            vector = [0.0] * self.dimensions
            for token in content_tokens(text):
                index = int(hashlib.sha256(token.encode("utf-8")).hexdigest()[:8], 16)
                vector[index % self.dimensions] += 1.0
            norm = math.sqrt(sum(value * value for value in vector))
            if norm:
                vector = [value / norm for value in vector]
            else:
                # An empty query still needs a unit vector to be comparable.
                vector[0] = 1.0
            vectors.append(vector)
        return EmbeddingResult(
            vectors=vectors,
            model=self.model,
            dimensions=self.dimensions,
        )


class FailingEmbedder:
    """Raises a provider error, for testing the FAILED path."""

    model = "failing-test"
    model_version = "failing-test/1"

    def __init__(self, *, dimensions: int = 768) -> None:
        self.dimensions = dimensions

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        raise EmbeddingProviderError("provider unavailable in test")


class WrongDimensionEmbedder:
    """Returns vectors of the wrong size, for testing the contract guard."""

    model = "wrong-dimension-test"
    model_version = "wrong-dimension-test/1"

    def __init__(self, dimensions: int = 768) -> None:
        self.dimensions = dimensions

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        raise EmbeddingDimensionError(
            f"provider returned {self.dimensions + 1} dimensions; expected {self.dimensions}"
        )


class GroundedChat:
    """Cites the first chunk id present in the prompt."""

    model = "fake-grounded-chat"

    def __init__(self, prefix: str = "وفقًا للسياسة") -> None:
        self.prefix = prefix

    async def generate(self, *, system: str, prompt: str) -> str:
        match = _UUID.search(prompt)
        if match is None:
            return "لا تتوفر معلومات كافية."
        return f"{self.prefix} [{match.group(0)}]."


class HallucinatingChat:
    """Cites an id that was never in the evidence."""

    model = "fake-hallucinating-chat"

    async def generate(self, *, system: str, prompt: str) -> str:
        return "وفقًا للسياسة [00000000-0000-0000-0000-000000000000]."


class FailingChat:
    """Simulates a provider outage."""

    model = "fake-failing-chat"

    async def generate(self, *, system: str, prompt: str) -> str:
        raise ChatProviderError("provider unavailable in test")
