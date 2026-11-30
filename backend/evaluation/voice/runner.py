"""Voice evaluation runner (P5.11).

Runs the deterministic routing baseline over reference transcripts. Real STT/WER
evaluation is externally blocked without audio and provider credentials; results
are never fabricated.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.agents.supervisor import classify_intent, detect_language  # noqa: E402

MANIFEST = Path(__file__).with_name("bilingual_audio_manifest.jsonl")


def load() -> list[dict]:
    return [json.loads(l) for l in MANIFEST.read_text(encoding="utf-8").splitlines() if l.strip()]


def run() -> dict:
    rows = load()
    results = []
    for case in rows:
        got = classify_intent(case["reference_transcript"])
        results.append({
            "id": case["id"], "language": case["language"], "category": case["category"],
            "expected_intent": case["expected_intent"], "predicted_intent": got,
            "correct": got == case["expected_intent"],
            "language_detected": detect_language(case["reference_transcript"]),
        })
    correct = sum(1 for r in results if r["correct"])
    return {
        "mode": "deterministic_reference_transcripts",
        "audio_source": "synthetic_no_audio",
        "provider_calls": 0,
        "cases": len(results),
        "intent_accuracy": round(correct / max(len(results), 1), 4),
        "real_stt_evaluation": "externally_blocked",
        "reason": "no operator-supplied audio corpus or configured STT provider",
        "results": results,
    }


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
