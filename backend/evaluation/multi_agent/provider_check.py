"""Non-secret provider availability checks for evaluation (P4.5.1).

Reports capability without printing credentials. Never exposes keys in output.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any


def _get(url: str, *, headers: dict[str, str] | None = None, timeout: float = 4.0) -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(2048).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception as exc:  # noqa: BLE001
        return 0, type(exc).__name__


def check_ollama() -> dict[str, Any]:
    base = (os.environ.get("OLLAMA_BASE_URL") or os.environ.get("OLLAMA_HOST") or "http://localhost:11434").strip()
    if not base.startswith("http"):
        base = "http://" + base
    status, body = _get(base.rstrip("/") + "/api/tags")
    models: list[str] = []
    if status == 200:
        try:
            models = [m.get("name", "") for m in json.loads(body).get("models", [])]
        except Exception:
            models = []
    return {
        "provider": "ollama", "endpoint_configured": bool(base),
        "reachable": status == 200, "http_status": status, "models": models[:20],
        "usable": status == 200 and bool(models),
    }


def check_dashscope() -> dict[str, Any]:
    key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if not key:
        return {"provider": "dashscope", "key_present": False, "reachable": False, "usable": False}
    status, _ = _get(
        "https://dashscope.aliyuncs.com/compatible-mode/v1/models",
        headers={"Authorization": f"Bearer {key}"},
        timeout=6.0,
    )
    return {
        "provider": "dashscope", "key_present": True,
        "reachable": status in {200, 401, 403},  # endpoint answered
        "http_status": status,
        "usable": status == 200,
        "note": "key value never emitted",
    }


def provider_report() -> dict[str, Any]:
    ollama = check_ollama()
    dashscope = check_dashscope()
    usable = [p["provider"] for p in (ollama, dashscope) if p.get("usable")]
    return {
        "providers": [ollama, dashscope],
        "usable_providers": usable,
        "real_provider_evaluation_available": bool(usable),
    }
