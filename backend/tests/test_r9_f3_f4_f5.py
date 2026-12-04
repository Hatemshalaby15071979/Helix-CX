"""R9-B2: F3 (dead mount), F4 (worker env), F5 (stale comment) regressions."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent


def _dockerfile_cmd() -> list[str]:
    line = next(
        line
        for line in (BACKEND / "Dockerfile").read_text().splitlines()
        if line.startswith("CMD ")
    )
    return json.loads(line[4:])


def _uvicorn_args(script: str, *, workers: str | None) -> list[str]:
    """Run the image CMD shell with a stub uvicorn to observe the real args."""
    with tempfile.TemporaryDirectory() as tmp:
        stub = Path(tmp) / "uvicorn"
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        stub.chmod(0o755)
        env = dict(os.environ)
        env["PATH"] = f"{tmp}:{env['PATH']}"
        env.pop("UVICORN_WORKERS", None)
        env.pop("UVICORN_THREADS", None)
        if workers is not None:
            env["UVICORN_WORKERS"] = workers
        result = subprocess.run(
            ["sh", "-c", script], env=env, capture_output=True, text=True, timeout=30
        )
    assert result.returncode == 0, result.stderr
    return result.stdout.split()


def test_f4_cmd_honors_uvicorn_workers():
    cmd = _dockerfile_cmd()
    assert cmd[:2] == ["sh", "-c"]
    args = _uvicorn_args(cmd[2], workers="7")
    assert args[args.index("--workers") + 1] == "7"
    assert args[args.index("--threads") + 1] == "4"  # ENV default


def test_f4_cmd_has_no_hardcoded_worker_count():
    raw = (BACKEND / "Dockerfile").read_text()
    assert "--workers" in raw and "${UVICORN_WORKERS" in raw
    assert '"--workers", "2"' not in raw
    # The ENV default is the only place a literal 2 may appear.
    assert "UVICORN_WORKERS=${WORKERS:-2}" in raw


def test_f3_no_dead_init_scripts_mount():
    for compose in ("docker-compose.yml", "docker-compose.prod.yml"):
        raw = (BACKEND / compose).read_text()
        mounts = [
            line for line in raw.splitlines() if line.lstrip().startswith("- ./init-scripts:")
        ]
        assert not mounts, (compose, mounts)
    assert not (BACKEND / "init-scripts").exists()


def test_f5_chat_purge_comment_matches_implementation():
    config = (BACKEND / "app/core/config.py").read_text()
    assert (
        "chat purge under the same per-tenant RLS; the purge is not implemented yet" not in config
    )
    retention = (BACKEND / "app/services/retention.py").read_text()
    assert "async def _purge_chat_tenant(" in retention
    assert "_purge_chat_tenant(" in retention.split("async def _purge_chat_tenant(")[1]
