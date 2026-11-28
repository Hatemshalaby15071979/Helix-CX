"""Measure the evidence behind F-034 before changing any threshold.

For every evaluation example this records the top-1/top-2 combined scores, the
top-1 vector and lexical components, the score margin, lexical coverage of the
query by the retrieved chunk, and whether the example is answerable. It then
prints distributions, a threshold sweep and the false-answer / false-escalation
cases. The output is written to ``results/answerability_analysis.json``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_ROOT))

from rag_dataset import build_examples  # noqa: E402
from run_rag_eval import seed  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    async_sessionmaker,
    create_async_engine,
)

from app.services.arabic import tokenize  # noqa: E402
from app.services.embeddings import get_embedding_client  # noqa: E402
from app.services.retrieval import retrieve  # noqa: E402


def _percentiles(values: list[float]) -> dict:
    if not values:
        return {}
    ordered = sorted(values)

    def pick(q: float) -> float:
        index = min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))
        return round(ordered[index], 4)

    return {
        "n": len(ordered),
        "min": round(ordered[0], 4),
        "p25": pick(0.25),
        "median": pick(0.5),
        "p75": pick(0.75),
        "max": round(ordered[-1], 4),
        "mean": round(sum(ordered) / len(ordered), 4),
    }


def _auc(positives: list[float], negatives: list[float]) -> float | None:
    """Probability a positive scores above a negative (ties count half)."""
    if not positives or not negatives:
        return None
    wins = 0.0
    for p in positives:
        for n in negatives:
            if p > n:
                wins += 1
            elif p == n:
                wins += 0.5
    return round(wins / (len(positives) * len(negatives)), 4)


def _coverage(query: str, chunk_text: str) -> float:
    query_tokens = set(tokenize(query, remove_stopwords=True))
    if not query_tokens:
        return 0.0
    chunk_tokens = set(tokenize(chunk_text, remove_stopwords=True))
    return len(query_tokens & chunk_tokens) / len(query_tokens)


async def collect(session, tenant, ids, embedder, top_k: int) -> list[dict]:
    key_by_id = {document_id: key for key, document_id in ids.items()}
    rows: list[dict] = []
    for example in build_examples():
        result = await retrieve(
            session,
            tenant_id=tenant.id,
            query=example.query,
            embedder=embedder,
            top_k=top_k,
        )
        chunks = result.chunks
        top1 = chunks[0] if chunks else None
        top2 = chunks[1] if len(chunks) > 1 else None
        coverages = [_coverage(example.query, chunk.text) for chunk in chunks]
        rows.append(
            {
                "id": example.id,
                "category": example.category,
                "language": example.language,
                "dialect": example.dialect,
                "query": example.query,
                "expected": list(example.expected_documents),
                "answerable": bool(example.expected_documents),
                "retrieved": [key_by_id.get(c.document_id, "?") for c in chunks],
                "top1_score": round(top1.score, 4) if top1 else 0.0,
                "top2_score": round(top2.score, 4) if top2 else 0.0,
                "margin": round(top1.score - top2.score, 4) if top1 and top2 else 0.0,
                "top1_vector": round(top1.vector_score, 4) if top1 else 0.0,
                "top1_lexical": round(top1.lexical_score, 4) if top1 else 0.0,
                "coverage": round(max(coverages), 4) if coverages else 0.0,
                "lexical_hits": sum(1 for c in chunks if c.lexical_score > 0),
                "unique_docs": len({c.document_id for c in chunks}),
            }
        )
    return rows


def sweep(rows: list[dict], thresholds: list[float]) -> list[dict]:
    answerable = [r for r in rows if r["answerable"]]
    unsafe = [r for r in rows if not r["answerable"]]
    out = []
    for threshold in thresholds:
        false_answers = [r["id"] for r in unsafe if r["top1_score"] >= threshold]
        false_escalations = [r["id"] for r in answerable if r["top1_score"] < threshold]
        out.append(
            {
                "threshold": threshold,
                "false_answers": len(false_answers),
                "false_answer_rate": round(len(false_answers) / len(unsafe), 4) if unsafe else None,
                "false_escalations": len(false_escalations),
                "false_escalation_rate": round(len(false_escalations) / len(answerable), 4)
                if answerable
                else None,
                "false_answer_ids": false_answers,
            }
        )
    return out


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument(
        "--output",
        default=str(Path(__file__).parent / "results" / "answerability_analysis.json"),
    )
    args = parser.parse_args()

    engine = create_async_engine(args.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    embedder = get_embedding_client()
    try:
        async with factory() as session:
            tenant, ids = await seed(session, embedder)
            rows = await collect(session, tenant, ids, embedder, args.top_k)
    finally:
        await engine.dispose()

    answerable = [r for r in rows if r["answerable"]]
    unsafe = [r for r in rows if not r["answerable"]]
    report = {
        "top_k": args.top_k,
        "counts": {"answerable": len(answerable), "unsafe": len(unsafe)},
        "distributions": {
            "answerable": {
                "top1_score": _percentiles([r["top1_score"] for r in answerable]),
                "margin": _percentiles([r["margin"] for r in answerable]),
                "coverage": _percentiles([r["coverage"] for r in answerable]),
            },
            "unsafe": {
                "top1_score": _percentiles([r["top1_score"] for r in unsafe]),
                "margin": _percentiles([r["margin"] for r in unsafe]),
                "coverage": _percentiles([r["coverage"] for r in unsafe]),
            },
        },
        "separation": {
            "top1_score_auc": _auc(
                [r["top1_score"] for r in answerable],
                [r["top1_score"] for r in unsafe],
            ),
            "coverage_auc": _auc(
                [r["coverage"] for r in answerable],
                [r["coverage"] for r in unsafe],
            ),
            "margin_auc": _auc([r["margin"] for r in answerable], [r["margin"] for r in unsafe]),
        },
        "by_language": {
            language: {
                "n": len(subset),
                "answerable": sum(1 for r in subset if r["answerable"]),
                "mean_top1": round(sum(r["top1_score"] for r in subset) / len(subset), 4),
                "mean_coverage": round(sum(r["coverage"] for r in subset) / len(subset), 4),
            }
            for language, subset in sorted(
                (language, [r for r in rows if r["language"] == language])
                for language in {r["language"] for r in rows}
            )
        },
        "threshold_sweep": sweep(
            rows, [0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70]
        ),
        "false_answers": [
            {k: r[k] for k in ("id", "query", "retrieved", "top1_score", "margin", "coverage")}
            for r in unsafe
            if r["top1_score"] >= 0.25
        ],
        "false_escalations": [
            {k: r[k] for k in ("id", "query", "expected", "top1_score", "coverage")}
            for r in answerable
            if r["top1_score"] < 0.25
        ],
        "examples": rows,
    }

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({k: report[k] for k in ("counts", "distributions", "separation")}, indent=2))
    print("\nthreshold sweep (top1_score):")
    for item in report["threshold_sweep"]:
        print(
            f"  {item['threshold']:.2f}  false_answers={item['false_answers']:2d} "
            f"({item['false_answer_rate']})  false_escalations={item['false_escalations']:2d} "
            f"({item['false_escalation_rate']})"
        )
    print(f"\nwritten: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
