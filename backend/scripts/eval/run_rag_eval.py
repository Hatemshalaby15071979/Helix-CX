"""Run the RAG evaluation against a real PostgreSQL database.

Usage::

    python3 scripts/eval/run_rag_eval.py --database-url postgresql+asyncpg://...

The harness seeds an isolated tenant with the fixed corpus using the configured
embedding provider, then measures retrieval and refusal metrics per example.
It does not invent numbers: if the chat model is unavailable, grounded-answer
accuracy is reported as ``null`` with the reason, while retrieval metrics are
still real.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_ROOT))

from rag_dataset import CORPUS, build_examples  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    async_sessionmaker,
    create_async_engine,
)

from app.models import Tenant  # noqa: E402
from app.services.answerability import assess_answerability  # noqa: E402
from app.services.citations import build_citations  # noqa: E402
from app.services.embeddings import get_embedding_client  # noqa: E402
from app.services.ingestion import ingest_document  # noqa: E402
from app.services.retrieval import retrieve  # noqa: E402


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def _dedupe(sequence: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in sequence:
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


async def seed(session, embedder) -> tuple[Tenant, dict[str, uuid.UUID]]:
    tenant = Tenant(
        name=f"RAG Eval {uuid.uuid4().hex[:6]}",
        domain=f"rag-{uuid.uuid4().hex[:8]}.example",
        email=f"rag-{uuid.uuid4().hex[:8]}@example.com",
        is_active=True,
        settings={"purpose": "evaluation"},
    )
    session.add(tenant)
    await session.commit()

    ids: dict[str, uuid.UUID] = {}
    for document in CORPUS:
        outcome = await ingest_document(
            session,
            tenant_id=tenant.id,
            created_by=None,
            filename=f"{document.key}.txt",
            data=document.text.encode("utf-8"),
            title=document.title,
            embedder=embedder,
        )
        if not outcome.published:
            raise RuntimeError(f"seed failed for {document.key}: {outcome.error}")
        if document.expires:
            outcome.document.expires_at = datetime.now(UTC) - timedelta(days=1)
            await session.commit()
        ids[document.key] = outcome.document.id
    return tenant, ids


async def evaluate(session, tenant, ids, embedder, top_k: int, limit: int | None) -> dict:
    examples = build_examples()
    if limit:
        examples = examples[:limit]

    rows = []
    latencies: list[float] = []
    for example in examples:
        started = time.perf_counter()
        result = await retrieve(
            session,
            tenant_id=tenant.id,
            query=example.query,
            embedder=embedder,
            top_k=top_k,
        )
        latency_ms = (time.perf_counter() - started) * 1000
        latencies.append(latency_ms)

        key_by_id = {document_id: key for key, document_id in ids.items()}
        retrieved = _dedupe([key_by_id.get(chunk.document_id, "") for chunk in result.chunks])[
            :top_k
        ]
        expected = list(example.expected_documents)
        decision = assess_answerability(result)

        if expected:
            hits = [key for key in retrieved if key in expected]
            recall = 1.0 if hits else 0.0
            precision = len(hits) / len(retrieved) if retrieved else 0.0
            mrr = 0.0
            for rank, key in enumerate(retrieved, start=1):
                if key in expected:
                    mrr = 1.0 / rank
                    break
        else:
            recall = precision = mrr = None

        if example.expected_behavior == "escalate":
            behavior_correct = not decision.sufficient
        else:
            behavior_correct = decision.sufficient

        citations = await build_citations(session, tenant_id=tenant.id, chunks=result.chunks)
        citation_valid = len(citations) == len({chunk.chunk_id for chunk in result.chunks})

        rows.append(
            {
                "id": example.id,
                "category": example.category,
                "language": example.language,
                "dialect": example.dialect,
                "query": example.query,
                "retrieved": retrieved,
                "expected": expected,
                "recall_at_k": recall,
                "precision_at_k": precision,
                "mrr": mrr,
                "behavior_correct": behavior_correct,
                "citation_valid": citation_valid,
                "evidence_reason": decision.reason,
                "latency_ms": round(latency_ms, 2),
            }
        )

    def aggregate(subset: list[dict]) -> dict:
        return {
            "examples": len(subset),
            "recall_at_k": _mean(
                [r["recall_at_k"] for r in subset if r["recall_at_k"] is not None]
            ),
            "precision_at_k": _mean(
                [r["precision_at_k"] for r in subset if r["precision_at_k"] is not None]
            ),
            "mrr": _mean([r["mrr"] for r in subset if r["mrr"] is not None]),
            "behavior_accuracy": _mean([1.0 if r["behavior_correct"] else 0.0 for r in subset]),
            "citation_validity": _mean([1.0 if r["citation_valid"] else 0.0 for r in subset]),
        }

    by_language: dict[str, list[dict]] = defaultdict(list)
    by_dialect: dict[str, list[dict]] = defaultdict(list)
    by_category: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_language[row["language"]].append(row)
        by_dialect[row["dialect"]].append(row)
        by_category[row["category"]].append(row)

    latencies.sort()
    p95_index = min(len(latencies) - 1, int(round(0.95 * (len(latencies) - 1))))
    return {
        "top_k": top_k,
        "overall": aggregate(rows),
        "by_language": {key: aggregate(value) for key, value in sorted(by_language.items())},
        "by_dialect": {key: aggregate(value) for key, value in sorted(by_dialect.items())},
        "by_category": {key: aggregate(value) for key, value in sorted(by_category.items())},
        "latency_ms": {
            "mean": round(sum(latencies) / len(latencies), 2),
            "p95": round(latencies[p95_index], 2),
        },
        "grounded_answer_accuracy": None,
        "grounded_answer_reason": (
            "not measured: no chat provider was invoked by this harness; "
            "answer-level accuracy is covered by tests/test_answers.py with an injected client"
        ),
        "examples": rows,
    }


def render_markdown(report: dict) -> str:
    lines = [
        "# RAG evaluation",
        "",
        f"- examples: {report['overall']['examples']}",
        f"- top_k: {report['top_k']}",
        f"- Recall@k: {report['overall']['recall_at_k']}",
        f"- Precision@k: {report['overall']['precision_at_k']}",
        f"- MRR: {report['overall']['mrr']}",
        f"- behaviour accuracy: {report['overall']['behavior_accuracy']}",
        f"- citation validity: {report['overall']['citation_validity']}",
        f"- latency mean / p95 ms: {report['latency_ms']['mean']} / {report['latency_ms']['p95']}",
        f"- grounded answer accuracy: {report['grounded_answer_accuracy']}",
        f"  - {report['grounded_answer_reason']}",
        "",
        "## By language",
        "",
        "| language | examples | recall | precision | mrr | behaviour | citations |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for key, value in report["by_language"].items():
        lines.append(
            f"| {key} | {value['examples']} | {value['recall_at_k']} | "
            f"{value['precision_at_k']} | {value['mrr']} | "
            f"{value['behavior_accuracy']} | {value['citation_validity']} |"
        )
    lines += [
        "",
        "## By category",
        "",
        "| category | examples | recall | precision | mrr | behaviour | citations |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for key, value in report["by_category"].items():
        lines.append(
            f"| {key} | {value['examples']} | {value['recall_at_k']} | "
            f"{value['precision_at_k']} | {value['mrr']} | "
            f"{value['behavior_accuracy']} | {value['citation_validity']} |"
        )
    return "\n".join(lines) + "\n"


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--output", default=str(Path(__file__).parent / "results" / "rag_eval.json")
    )
    args = parser.parse_args()

    engine = create_async_engine(args.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    embedder = get_embedding_client()
    try:
        async with factory() as session:
            tenant, ids = await seed(session, embedder)
            report = await evaluate(session, tenant, ids, embedder, args.top_k, args.limit)
    finally:
        await engine.dispose()

    report["generated_at"] = datetime.now(UTC).isoformat()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    output.with_suffix(".md").write_text(render_markdown(report), encoding="utf-8")

    print(json.dumps({key: report[key] for key in ("overall", "latency_ms")}, indent=2))
    print(f"written: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
