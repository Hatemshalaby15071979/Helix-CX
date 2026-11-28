"""Prove vector retrieval against a real PostgreSQL + pgvector instance.

Runs independently of the application schema (which is currently broken), so the
result is evidence about pgvector and the embedding contract, not about the
unfinished ORM layer.

Run:
    docker run -d --name helix-pg -e POSTGRES_PASSWORD=pg -e POSTGRES_DB=helix \
      -p 5433:5432 pgvector/pgvector:pg16
    python scripts/audit/pgvector_probe.py

Writes scripts/audit/evidence/pgvector_retrieval_probe.json
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import asyncpg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.services.embeddings import OllamaEmbeddingClient  # noqa: E402

DSN = os.environ.get("PROBE_DATABASE_URL", "postgresql://postgres:pg@127.0.0.1:5433/helix")
DIMENSIONS = 768

CORPUS = {
    "ar_refund": (
        "سياسة استرداد المبلغ: يحق للعميل استرداد كامل المبلغ خلال ١٤ يوماً من تاريخ الشراء."
    ),
    "ar_shipping": "مدة التوصيل داخل المملكة من يومين إلى خمسة أيام عمل.",
    "en_refund": "Refund policy: customers may request a full refund within 14 days of purchase.",
    "en_shipping": "Delivery within the Kingdom takes two to five business days.",
}
QUERIES = {
    "ar_refund_query": "أريد استرجاع أموالي بعد الشراء",
    "en_shipping_query": "how long does delivery take",
    "ar_dialect_query": "العميل عايز يرجع الطلب وياخد فلوسه",
}


async def main() -> int:
    evidence: dict = {
        "generated_at": datetime.now(UTC).isoformat(),
        "dsn": DSN.replace(":pg@", ":***@"),
        "expected_dimensions": DIMENSIONS,
    }
    client = OllamaEmbeddingClient()

    conn = await asyncpg.connect(DSN)
    try:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        evidence["pgvector_version"] = await conn.fetchval(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        )
        evidence["postgres_version"] = (await conn.fetchval("SELECT version()")).split(",")[0]

        await conn.execute("DROP TABLE IF EXISTS probe_chunks")
        await conn.execute(
            f"CREATE TABLE probe_chunks ("
            f"  id text PRIMARY KEY,"
            f"  body text NOT NULL,"
            f"  embedding vector({DIMENSIONS}) NOT NULL)"
        )

        doc_embeddings = await client.embed(list(CORPUS.values()))
        for (key, body), vector in zip(CORPUS.items(), doc_embeddings.vectors, strict=True):
            await conn.execute(
                "INSERT INTO probe_chunks (id, body, embedding) VALUES ($1, $2, $3::vector)",
                key,
                body,
                json.dumps(vector),
            )
        evidence["inserted"] = len(CORPUS)
        evidence["insert_dimensions"] = doc_embeddings.dimensions

        rankings: dict[str, list] = {}
        for qname, qtext in QUERIES.items():
            query_vector = (await client.embed([qtext])).vectors[0]
            rows = await conn.fetch(
                "SELECT id, body, 1 - (embedding <=> $1::vector) AS cosine_similarity "
                "FROM probe_chunks ORDER BY embedding <=> $1::vector LIMIT 3",
                json.dumps(query_vector),
            )
            rankings[qname] = [
                {"id": r["id"], "cosine_similarity": round(r["cosine_similarity"], 4)} for r in rows
            ]
        evidence["ranking"] = rankings

        # The audit's central claim: a 768-vector cannot enter a vector(1024) column.
        await conn.execute("ALTER TABLE probe_chunks ADD COLUMN legacy vector(1024)")
        wrong_dim = await client.embed(["dimension mismatch check"])
        try:
            await conn.execute(
                "UPDATE probe_chunks SET legacy = $1::vector WHERE id = 'ar_refund'",
                json.dumps(wrong_dim.vectors[0]),
            )
            evidence["wrong_dimension_rejected"] = False
            evidence["wrong_dimension_error"] = None
        except asyncpg.PostgresError as exc:
            evidence["wrong_dimension_rejected"] = True
            evidence["wrong_dimension_error"] = str(exc).strip().splitlines()[0]

        evidence["recall_top1_correct"] = {
            "ar_refund_query": rankings["ar_refund_query"][0]["id"] == "ar_refund",
            "en_shipping_query": rankings["en_shipping_query"][0]["id"] == "en_shipping",
            "ar_dialect_query": rankings["ar_dialect_query"][0]["id"] == "ar_refund",
        }
    finally:
        await conn.close()

    evidence["status"] = "MEASURED"
    out = ROOT / "scripts" / "audit" / "evidence" / "pgvector_retrieval_probe.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(evidence, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
