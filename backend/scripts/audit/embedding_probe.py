"""Probe the configured embedding provider and record its real output contract.

Run:
    python scripts/audit/embedding_probe.py

Queries the Ollama HTTP API directly (no application code in the path) so the
measurement is independent of anything this repository claims.

Writes scripts/audit/evidence/embedding_provider_probe.json
"""

from __future__ import annotations

import asyncio
import json
import math
import os
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("EMBEDDING_MODEL", "nomic-embed-text:latest")

SAMPLES = {
    "english": "The customer requested a refund for order 4471.",
    "arabic_msa": "طلب العميل استرداد المبلغ عن الطلب رقم ٤٤٧١.",
    "arabic_dialect": "العميل عايز يرجع الطلب وياخد فلوسه تاني.",
}


async def main() -> int:
    evidence: dict = {
        "generated_at": datetime.now(UTC).isoformat(),
        "base_url": BASE_URL,
        "configured_model": MODEL,
        "samples": {},
    }

    async with httpx.AsyncClient(timeout=120.0) as client:
        try:
            version = (await client.get(f"{BASE_URL}/api/version")).json()
        except Exception as exc:  # noqa: BLE001 - probe must report, not raise
            evidence["status"] = "UNREACHABLE"
            evidence["error"] = f"{type(exc).__name__}: {exc}"
            _write(evidence)
            print(json.dumps(evidence, indent=2))
            return 2
        evidence["provider_version"] = version.get("version")

        tags = (await client.get(f"{BASE_URL}/api/tags")).json()
        evidence["available_models"] = [m.get("name") for m in tags.get("models", [])]

        show = (await client.post(f"{BASE_URL}/api/show", json={"model": MODEL})).json()
        evidence["model_details"] = show.get("details", {})
        evidence["model_info_subset"] = {
            k: v
            for k, v in (show.get("model_info") or {}).items()
            if "embed" in k.lower() or "hidden" in k.lower() or "context" in k.lower()
        }

        for label, text in SAMPLES.items():
            resp = await client.post(f"{BASE_URL}/api/embed", json={"model": MODEL, "input": text})
            resp.raise_for_status()
            vector = resp.json()["embeddings"][0]
            norm = math.sqrt(sum(x * x for x in vector))
            evidence["samples"][label] = {
                "dimensions": len(vector),
                "l2_norm": round(norm, 9),
                "finite": all(math.isfinite(x) for x in vector),
                "first_three": [round(x, 6) for x in vector[:3]],
                "char_length": len(text),
            }

    dims = {v["dimensions"] for v in evidence["samples"].values()}
    norms = [v["l2_norm"] for v in evidence["samples"].values()]
    evidence["conclusion"] = {
        "dimensions_consistent_across_languages": len(dims) == 1,
        "measured_dimensions": sorted(dims),
        "output_is_l2_normalised": all(abs(n - 1.0) < 1e-3 for n in norms),
        "declared_in_repo_before_fix": 1024,
        "matches_declared": 1024 in dims,
    }
    evidence["status"] = "MEASURED"
    _write(evidence)
    print(json.dumps(evidence, indent=2, ensure_ascii=False))
    return 0


def _write(evidence: dict) -> None:
    out = ROOT / "scripts" / "audit" / "evidence" / "embedding_provider_probe.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
