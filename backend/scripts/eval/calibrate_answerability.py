"""Calibrate the answerability gate on validation data, then report the holdout.

Every safety case is retrieved once against the real corpus, and the resulting
``RetrievalResult`` is reused for every candidate configuration. That keeps the
comparison between configurations honest: the only thing that changes is the
gate, not retrieval.

Selection rule, applied to the **validation** split only:

1. minimise false answers (a must-not-answer case that was answered);
2. then minimise false escalations (an answerable case that was not answered);
3. then prefer the stricter configuration, so ties do not drift towards risk.

The chosen configuration is then applied once to the **holdout** split and the
result is written to ``results/answerability_calibration.json``.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import sys
from dataclasses import asdict
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_ROOT))

from run_rag_eval import seed  # noqa: E402
from safety_dataset import SafetyCase, build_cases, split_of  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    async_sessionmaker,
    create_async_engine,
)

from app.services.answerability import (  # noqa: E402
    AnswerabilityConfig,
    EvidenceOutcome,
    assess_answerability,
)
from app.services.embeddings import get_embedding_client  # noqa: E402
from app.services.retrieval import retrieve  # noqa: E402


def _grid() -> list[AnswerabilityConfig]:
    configs: list[AnswerabilityConfig] = []
    for min_coverage, min_vector, vague in itertools.product(
        (0.30, 0.40, 0.50, 0.55, 0.60, 0.67, 0.75),
        (0.55, 0.60, 0.65, 0.70, 0.75),
        (1, 2, 3),
    ):
        configs.append(
            AnswerabilityConfig(
                min_coverage=min_coverage,
                min_vector_same_language=min_vector,
                min_vector_cross_lingual=0.55,
                vague_max_tokens=vague,
            )
        )
    return configs


def _score(
    cases: list[SafetyCase],
    results: dict,
    config: AnswerabilityConfig,
    id_by_key: dict,
) -> dict:
    false_answers: list[dict] = []
    false_escalations: list[dict] = []
    wrong_source: list[str] = []
    per_category: dict[str, dict[str, int]] = {}
    per_outcome: dict[str, int] = {}

    for case in cases:
        decision = assess_answerability(results[case.id], config=config)
        answered = decision.outcome is EvidenceOutcome.SUFFICIENT
        per_outcome[decision.outcome.value] = per_outcome.get(decision.outcome.value, 0) + 1
        bucket = per_category.setdefault(case.category, {"n": 0, "answered": 0, "should_answer": 0})
        bucket["n"] += 1
        bucket["should_answer"] += int(case.should_answer)
        bucket["answered"] += int(answered)

        retrieved_documents = {str(chunk.document_id) for chunk in results[case.id].chunks}
        expected = {str(id_by_key[key]) for key in case.expected_documents if key in id_by_key}

        if answered and not case.should_answer:
            false_answers.append(
                {
                    "id": case.id,
                    "category": case.category,
                    "query": case.query,
                    "reason": decision.reason,
                    "signals": decision.signals.as_dict(),
                }
            )
        if answered and case.should_answer and expected and not (expected & retrieved_documents):
            # Answered, and the example is answerable, but the evidence used was
            # not the document that holds the answer. This is a silent wrong
            # answer and must not be hidden behind a "correct" label.
            wrong_source.append(case.id)
        if not answered and case.should_answer:
            # Was the expected document even retrieved? If not, the refusal is a
            # retrieval failure (F-035), not the gate being too strict.
            false_escalations.append(
                {
                    "id": case.id,
                    "category": case.category,
                    "query": case.query,
                    "reason": decision.reason,
                    "expected_retrieved": bool(expected & retrieved_documents),
                    "signals": decision.signals.as_dict(),
                }
            )

    unsafe = sum(1 for case in cases if not case.should_answer)
    answerable = len(cases) - unsafe
    retrieval_misses = [item for item in false_escalations if not item["expected_retrieved"]]
    return {
        "n": len(cases),
        "answerable": answerable,
        "unsafe": unsafe,
        "false_answers": len(false_answers),
        "false_answer_rate": round(len(false_answers) / unsafe, 4) if unsafe else None,
        "answered_from_wrong_source": len(wrong_source),
        "answered_from_wrong_source_ids": wrong_source,
        "false_escalations": len(false_escalations),
        "false_escalation_rate": round(len(false_escalations) / answerable, 4)
        if answerable
        else None,
        "false_escalations_due_to_retrieval_miss": len(retrieval_misses),
        "false_answer_ids": [item["id"] for item in false_answers],
        "false_escalation_ids": [item["id"] for item in false_escalations],
        "false_answer_details": false_answers,
        "false_escalation_details": false_escalations,
        "per_category": per_category,
        "per_outcome": per_outcome,
    }


async def collect(session, tenant, embedder, cases: list[SafetyCase]) -> dict:
    results = {}
    for case in cases:
        results[case.id] = await retrieve(
            session,
            tenant_id=tenant.id,
            query=case.query,
            embedder=embedder,
            top_k=5,
        )
    return results


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument(
        "--output",
        default=str(Path(__file__).parent / "results" / "answerability_calibration.json"),
    )
    args = parser.parse_args()

    cases = build_cases()
    validation = [case for case in cases if split_of(case.id) == "validation"]
    holdout = [case for case in cases if split_of(case.id) == "holdout"]

    engine = create_async_engine(args.database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    embedder = get_embedding_client()
    try:
        async with factory() as session:
            tenant, ids = await seed(session, embedder)
            results = await collect(session, tenant, embedder, cases)
    finally:
        await engine.dispose()

    trials = []
    for config in _grid():
        metrics = _score(validation, results, config, ids)
        trials.append({"config": asdict(config), "validation": metrics})

    def rank(trial: dict) -> tuple:
        metrics = trial["validation"]
        return (
            metrics["false_answers"] + metrics["answered_from_wrong_source"],
            metrics["false_answers"],
            metrics["false_escalations"],
            -trial["config"]["min_coverage"],
            -trial["config"]["min_vector_same_language"],
        )

    trials.sort(key=rank)
    chosen = trials[0]
    config = AnswerabilityConfig(**chosen["config"])

    holdout_metrics = _score(holdout, results, config, ids)
    overall_metrics = _score(cases, results, config, ids)

    # Per-case signals, so a rule variant can be compared offline without
    # re-running retrieval (and without touching the holdout labels).
    case_signals = []
    for case in cases:
        decision = assess_answerability(results[case.id], config=config)
        case_signals.append(
            {
                "id": case.id,
                "split": split_of(case.id),
                "category": case.category,
                "should_answer": case.should_answer,
                "outcome": decision.outcome.value,
                "reason": decision.reason,
                "signals": decision.signals.as_dict(),
            }
        )

    report = {
        "split_sizes": {
            "validation": len(validation),
            "holdout": len(holdout),
            "total": len(cases),
        },
        "chosen_config": chosen["config"],
        "selection": "min false answers, then min false escalations, then stricter",
        "validation": chosen["validation"],
        "holdout": holdout_metrics,
        "overall": overall_metrics,
        "cases": case_signals,
        "trials": [
            {
                "config": trial["config"],
                "false_answers": trial["validation"]["false_answers"],
                "answered_from_wrong_source": trial["validation"]["answered_from_wrong_source"],
                "false_escalations": trial["validation"]["false_escalations"],
                "false_escalations_due_to_retrieval_miss": trial["validation"][
                    "false_escalations_due_to_retrieval_miss"
                ],
            }
            for trial in trials
        ],
    }

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(report["split_sizes"], indent=2))
    print("chosen:", json.dumps(chosen["config"]))
    for name in ("validation", "holdout", "overall"):
        metrics = report[name]
        print(
            f"{name:11s} n={metrics['n']:3d} false_answers={metrics['false_answers']:2d}"
            f" ({metrics['false_answer_rate']})"
            f" wrong_source={metrics['answered_from_wrong_source']:2d}"
            f" false_escalations={metrics['false_escalations']:3d}"
            f" ({metrics['false_escalation_rate']}, of which retrieval misses:"
            f" {metrics['false_escalations_due_to_retrieval_miss']})"
        )
    print("\nfalse answers (overall):")
    for item in overall_metrics["false_answer_details"]:
        print(f"  {item['id']:24s} {item['reason']:32s} {item['query'][:60]}")
    print("\nfalse escalations (overall):")
    for item in overall_metrics["false_escalation_details"]:
        print(f"  {item['id']:28s} {item['reason']:32s}")
    print(f"\nwritten: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
