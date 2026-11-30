"""Real-provider evaluation (Phase 9).

Uses the locally configured Ollama provider with its actual models. No mocked
responses. Explicitly refuses to run when the provider is unavailable.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import httpx  # noqa: E402

from app.core.config import settings  # noqa: E402
from evaluation.multi_agent.runner import load_corpus  # noqa: E402
from evaluation.multi_agent.provider_check import provider_report  # noqa: E402

OUT = Path(__file__).with_name("real_provider_report.json")

SYSTEM = (
    "Classify the customer's intent. Reply with exactly one of: "
    "knowledge, crm_inquiry, general_support, complaint, combined. No other text."
)


async def _chat(message: str) -> dict:
    """Real Ollama chat call with token accounting from the provider response."""
    payload = {
        "model": settings.CHAT_MODEL,
        "stream": False,
        "think": False,  # intent label only; reasoning is not an output contract
        "options": {"temperature": 0.0, "num_predict": 32},
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": message[:400]},
        ],
    }
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=120.0) as client:
        response = await client.post(
            settings.OLLAMA_BASE_URL.rstrip("/") + "/api/chat", json=payload
        )
        response.raise_for_status()
        body = response.json()
    return {
        "text": str(body.get("message", {}).get("content", "")).strip().lower(),
        "prompt_tokens": body.get("prompt_eval_count"),
        "completion_tokens": body.get("eval_count"),
        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
    }


def _valid_intent(text: str) -> str | None:
    for intent in ("knowledge", "crm_inquiry", "general_support", "complaint", "combined"):
        if intent in text:
            return intent
    return None


async def run(mode: str = "llm_proposed", limit: int = 6) -> dict:
    report = provider_report()
    if not report["real_provider_evaluation_available"]:
        return {
            "mode": mode, "status": "BLOCKED", "provider_report": report,
            "reason": "no usable real provider",
        }
    if os.environ.get("HELIX_REAL_PROVIDER_EVAL", "").strip().lower() not in {"1", "true", "yes"}:
        return {
            "mode": mode, "status": "BLOCKED", "provider_report": report,
            "reason": "HELIX_REAL_PROVIDER_EVAL not enabled",
        }

    corpus = load_corpus()[:limit]
    rows = []
    for case in corpus:
        result = await _chat(case["message"])
        proposed = _valid_intent(result["text"])
        from app.agents.supervisor import build_plan, classify_intent
        import uuid

        validated = build_plan(
            message=case["message"], conversation_id=uuid.uuid4(), tenant_id=uuid.uuid4(),
            requester_id=uuid.uuid4(), parent_execution_id=uuid.uuid4(),
            principal_permissions=frozenset({"customer:read"}),
            proposed_intent=proposed,
        ).intent
        rows.append({
            "id": case["id"], "language": case["language"],
            "expected": case["expected_intent"],
            "deterministic": classify_intent(case["message"]),
            "llm_proposed": proposed, "validated": validated,
            "raw": result["text"][:80],
            "latency_ms": result["latency_ms"],
            "prompt_tokens": result["prompt_tokens"],
            "completion_tokens": result["completion_tokens"],
        })

    def acc(key):
        ok = sum(1 for r in rows if r[key] == r["expected"])
        return round(ok / max(len(rows), 1), 4)

    return {
        "mode": mode, "status": "PASS", "provider": "ollama",
        "model": settings.CHAT_MODEL, "embedding_model": settings.EMBEDDING_MODEL,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cases": len(rows),
        "accuracy": {"deterministic": acc("deterministic"), "llm_proposed": acc("llm_proposed"),
                     "validated": acc("validated")},
        "mean_latency_ms": round(sum(r["latency_ms"] for r in rows) / max(len(rows), 1), 1),
        "total_completion_tokens": sum(r["completion_tokens"] or 0 for r in rows),
        "rows": rows,
        "note": "Real provider calls; no mocked responses.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Real-provider multi-agent evaluation")
    parser.add_argument("--mode", default="llm_proposed", choices=["llm_proposed", "validated"])
    parser.add_argument("--limit", type=int, default=6)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    report = asyncio.run(run(args.mode, args.limit))
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=2))


if __name__ == "__main__":
    main()
