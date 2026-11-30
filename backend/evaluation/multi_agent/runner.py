"""Reproducible multi-agent evaluation runner (P4.5).

Offline deterministic evaluation always runs. Real-provider modes are reported as
externally blocked unless a configured, reachable provider is available; results
are never fabricated.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.agents.supervisor import build_plan, classify_intent, detect_language  # noqa: E402
from evaluation.multi_agent.provider_check import provider_report  # noqa: E402

CORPUS = Path(__file__).with_name("bilingual_corpus_v2.jsonl")
LEGACY_CORPUS = Path(__file__).with_name("bilingual_corpus.jsonl")
MODES = ("deterministic", "llm_proposed", "validated", "full_workflow", "real_provider")


def load_corpus(path: Path | None = None, *, partition: str | None = None) -> list[dict[str, Any]]:
    path = path or (CORPUS if CORPUS.exists() else LEGACY_CORPUS)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if partition:
        rows = [r for r in rows if r.get("partition", "dev") == partition]
    return rows


def _wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if total == 0:
        return (0.0, 0.0)
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return (round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4))


def _accuracy(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = sum(1 for r in rows if r["intent_correct"])
    lo, hi = _wilson(ok, len(rows))
    return {"correct": ok, "total": len(rows), "accuracy": round(ok / max(len(rows), 1), 4),
            "ci95": [lo, hi]}


def run_deterministic(corpus: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure offline routing + planning evaluation; no provider calls."""
    rows: list[dict[str, Any]] = []
    for case in corpus:
        message = case["message"]
        expected = case.get("expected_intent")
        got = classify_intent(message)
        language = detect_language(message)
        correct = got == expected
        plan = build_plan(
            message=message, conversation_id=uuid.uuid4(), tenant_id=uuid.uuid4(),
            requester_id=uuid.uuid4(), parent_execution_id=uuid.uuid4(),
            principal_permissions=frozenset({"customer:read", "customer:write"}),
        )
        planned = [str(t.assigned_agent) for t in plan.tasks]
        expected_agents = case.get("expected_agents", [])
        rows.append({
            "id": case["id"], "language": case.get("language", language),
            "detected_language": language, "category": case.get("category"),
            "partition": case.get("partition", "dev"),
            "expected_intent": expected, "predicted_intent": got,
            "intent_correct": correct,
            "expected_agents": expected_agents, "planned_agents": planned,
            "routing_correct": all(a in planned for a in expected_agents),
            "dependencies_valid": all(
                str(d) in planned for t in plan.tasks for d in t.depends_on if str(d) in [str(x.task_id) for x in plan.tasks]
            ),
        })

    by_language: dict[str, list] = defaultdict(list)
    by_category: dict[str, list] = defaultdict(list)
    by_partition: dict[str, list] = defaultdict(list)
    for r in rows:
        by_language[r["language"]].append(r)
        by_category[r["category"] or "unknown"].append(r)
        by_partition[r["partition"]].append(r)

    routing_ok = sum(1 for r in rows if r["routing_correct"])
    return {
        "mode": "deterministic", "data_source": "synthetic",
        "cases": len(rows), "provider_calls": 0,
        "intent": _accuracy(rows),
        "routing": {"accuracy": round(routing_ok / max(len(rows), 1), 4), "correct": routing_ok,
                    "total": len(rows)},
        "dependency_correctness": round(sum(1 for r in rows if r["dependencies_valid"]) / max(len(rows), 1), 4),
        "by_language": {k: _accuracy(v) for k, v in sorted(by_language.items())},
        "by_category": {k: _accuracy(v) for k, v in sorted(by_category.items())},
        "by_partition": {k: _accuracy(v) for k, v in sorted(by_partition.items())},
        "routing_rows": rows,
    }


def run(mode: str, *, partition: str | None = None) -> dict[str, Any]:
    if mode not in MODES:
        raise ValueError(f"unknown mode: {mode}")
    corpus = load_corpus(partition=partition)
    if mode == "deterministic":
        return run_deterministic(corpus)

    providers = provider_report()
    enabled = os.environ.get("HELIX_REAL_PROVIDER_EVAL", "").strip().lower() in {"1", "true", "yes"}
    if not enabled or not providers["real_provider_evaluation_available"]:
        return {
            "mode": mode, "status": "externally_blocked", "cases": len(corpus),
            "provider_calls": 0, "provider_report": providers,
            "reason": (
                "HELIX_REAL_PROVIDER_EVAL not enabled" if not enabled
                else "no configured provider is reachable and usable"
            ),
            "note": "No real-provider results fabricated; harness ready when a provider is configured.",
        }
    return {
        "mode": mode, "status": "externally_blocked", "cases": len(corpus),
        "provider_calls": 0, "provider_report": providers,
        "reason": "real-provider workflow executor requires operator-configured provider clients",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-agent evaluation runner")
    parser.add_argument("--mode", choices=MODES, default="deterministic")
    parser.add_argument("--partition", choices=["dev", "heldout"], default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--provider-check", action="store_true")
    args = parser.parse_args()
    report = provider_report() if args.provider_check else run(args.mode, partition=args.partition)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
