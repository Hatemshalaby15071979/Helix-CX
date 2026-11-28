"""Re-embed rows whose recorded embedding model no longer matches the configured one.

Model changes must be explicit. This script finds every row that is unembedded
or was embedded by a different model/version and re-embeds it in batches, so a
model swap never leaves a mixed vector space behind.

Usage:
    python scripts/reindex.py                 # dry run: report only
    python scripts/reindex.py --apply         # perform re-embedding
    python scripts/reindex.py --apply --limit 100
    python scripts/reindex.py --tenant <uuid> --apply

Exit codes: 0 success, 1 provider/schema error, 2 nothing to do (dry run).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import or_, select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db import AsyncSessionLocal  # noqa: E402
from app.models import Customer, Document, DocumentChunk  # noqa: E402
from app.services.embeddings import (  # noqa: E402
    EmbeddingError,
    OllamaEmbeddingClient,
)


def version_string(contract) -> str:
    """Record what actually produced the vector, not a guess."""
    parts = [
        contract.family or "unknown",
        contract.parameter_size or "unknown",
        contract.quantization or "unknown",
    ]
    return "/".join(parts)


def _stale_filter(model_cls, model_name: str):
    return or_(
        model_cls.embedding.is_(None),
        model_cls.embedding_model.is_(None),
        model_cls.embedding_model != model_name,
    )


async def run(apply: bool, limit: int | None, tenant_id: str | None) -> int:
    client = OllamaEmbeddingClient()
    try:
        contract = await client.probe()
    except EmbeddingError as exc:
        print(f"[fatal] {exc}")
        return 1

    version = version_string(contract)
    print(f"provider model      : {contract.model}")
    print(f"provider dimensions : {contract.dimensions}")
    print(f"recorded version    : {version}")
    print(f"mode                : {'APPLY' if apply else 'DRY RUN'}")

    total_seen = 0
    total_updated = 0

    async with AsyncSessionLocal() as session:
        plans = [
            (DocumentChunk, "text", "document_chunks"),
            (Document, "content", "documents"),
            (Customer, "business_name", "customers"),
        ]

        for model_cls, text_attr, label in plans:
            stmt = select(model_cls).where(_stale_filter(model_cls, settings.EMBEDDING_MODEL))
            if tenant_id and hasattr(model_cls, "tenant_id"):
                stmt = stmt.where(model_cls.tenant_id == tenant_id)
            if limit:
                stmt = stmt.limit(limit)

            rows = (await session.execute(stmt)).scalars().all()
            total_seen += len(rows)
            print(f"\n{label}: {len(rows)} stale row(s)")
            if not rows:
                continue

            texts = []
            keep = []
            for row in rows:
                text = getattr(row, text_attr, None)
                if not text or not str(text).strip():
                    print(f"  skip {row.id}: no text in '{text_attr}'")
                    continue
                texts.append(str(text))
                keep.append(row)

            if not texts:
                continue

            if not apply:
                print(f"  would re-embed {len(texts)} row(s)")
                total_updated += len(texts)
                continue

            result = await client.embed(texts)
            now = datetime.now(UTC)
            for row, vector in zip(keep, result.vectors, strict=True):
                row.embedding = vector
                row.embedding_model = result.model
                row.embedding_model_version = version
                row.embedded_at = now
                if hasattr(row, "is_embedded"):
                    row.is_embedded = True
            await session.commit()
            total_updated += len(keep)
            print(f"  re-embedded {len(keep)} row(s)")

    print(f"\nstale rows seen : {total_seen}")
    print(f"rows {'updated' if apply else 'to update'}: {total_updated}")
    if not apply and total_seen:
        print("\nRe-run with --apply to write the new vectors.")
        return 2
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write embeddings")
    parser.add_argument("--limit", type=int, default=None, help="max rows per table")
    parser.add_argument("--tenant", dest="tenant_id", default=None, help="restrict to one tenant")
    args = parser.parse_args()
    return asyncio.run(run(args.apply, args.limit, args.tenant_id))


if __name__ == "__main__":
    raise SystemExit(main())
