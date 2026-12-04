"""Provider-neutral OpenAI-compatible STT/TTS evaluation harness.

This is an EVALUATION tool, not production code. It talks to any endpoint that
implements the OpenAI audio API:

  GET  {tts_url}/models
  POST {tts_url}/audio/speech
  POST {stt_url}/audio/transcriptions

It never starts a real provider. Use ``--mock`` to exercise the pipeline against
the bundled stdlib mock (``mock_provider.py``); that proves plumbing, not
recognition quality.

Subcommands:
  health       GET /models on TTS and STT, report status and auth result.
  roundtrip    TTS every phrase, STT the audio, compute normalised CER.
  concurrency  N simultaneous round-trips for each target in thresholds.yml.
  resources    sample CPU/RAM/GPU while a concurrency run executes.
  failures     drive the app's real adapters through empty/truncated/500/badwav.
  all          health + roundtrip + concurrency + resources + failures.

Thresholds are read from ``thresholds.yml``. A null threshold yields the
verdict "OWNER TO DECIDE"; the harness never invents pass/fail.

Run with the backend venv so ``app.services.arabic`` is importable, e.g.:

  cd backend
  .venv/bin/python ../ops/voice-evidence/provider_eval/harness.py --mock all
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import struct
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PHRASES = json.loads((HERE / "phrases_ar.json").read_text(encoding="utf-8"))
THRESHOLDS = yaml.safe_load((HERE / "thresholds.yml").read_text(encoding="utf-8"))


def _ensure_backend_on_path() -> None:
    backend = REPO / "backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))


def normalize_arabic(text: str) -> str:
    """Reuse the repository's search normalisation so CER matches the app."""
    _ensure_backend_on_path()
    try:
        from app.services.arabic import normalize_arabic as _norm

        return _norm(text)
    except Exception:  # noqa: BLE001 - fall back to a conservative local form
        return " ".join(text.split())


def edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    ref = normalize_arabic(reference)
    hyp = normalize_arabic(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return edit_distance(ref, hyp) / len(ref)


def wav_duration(audio: bytes) -> float | None:
    try:
        if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
            return None
        rate = block_align = None
        pos = 12
        while pos + 8 <= len(audio):
            cid = audio[pos : pos + 4]
            size = struct.unpack("<I", audio[pos + 4 : pos + 8])[0]
            if cid == b"fmt ":
                _fmt, _ch, rate, _br, block_align, _bits = struct.unpack(
                    "<HHIIHH", audio[pos + 8 : pos + 8 + 16]
                )
            elif cid == b"data" and rate and block_align:
                return size / (rate * block_align)
            pos += 8 + size + (size % 2)
        return None
    except (struct.error, ZeroDivisionError):
        return None


def _auth(api_key: str | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


async def health(client: httpx.AsyncClient, cfg: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in ("tts", "stt"):
        url = cfg[f"{name}_url"]
        try:
            r = await client.get(f"{url}/models", headers=_auth(cfg["api_key"]))
            out[name] = {
                "url": url,
                "status": r.status_code,
                "healthy": r.status_code == 200,
            }
        except httpx.HTTPError as exc:
            out[name] = {
                "url": url,
                "status": None,
                "healthy": False,
                "error": type(exc).__name__,
            }
    return out


async def _roundtrip_once(
    client: httpx.AsyncClient, cfg: dict[str, Any], text: str
) -> dict[str, Any]:
    t0 = time.perf_counter()
    mock_header = {"X-Mock-Transcript": quote(text, safe="")}
    try:
        r = await client.post(
            f"{cfg['tts_url']}/audio/speech",
            headers={**_auth(cfg["api_key"]), **mock_header},
            json={
                "model": cfg["tts_model"],
                "input": text,
                "voice": cfg["voice"],
                "response_format": "wav",
            },
        )
        r.raise_for_status()
        audio = r.content
        t_synth = time.perf_counter() - t0
        if not audio:
            return {"ok": False, "error": "empty_tts_body", "text": text}
        duration = wav_duration(audio)
        s0 = time.perf_counter()
        st = await client.post(
            f"{cfg['stt_url']}/audio/transcriptions",
            headers={**_auth(cfg["api_key"]), **mock_header},
            files={"file": ("turn.wav", audio, "audio/wav")},
            data={"model": cfg["stt_model"], "response_format": "json"},
        )
        st.raise_for_status()
        t_stt = time.perf_counter() - s0
        hyp = str(st.json().get("text", ""))
        return {
            "ok": True,
            "text": text,
            "hypothesis": hyp,
            "cer": cer(text, hyp),
            "tts_ms": round(t_synth * 1000, 1),
            "stt_ms": round(t_stt * 1000, 1),
            "total_ms": round((time.perf_counter() - t0) * 1000, 1),
            "audio_seconds": duration,
            "rtf": round(t_synth / duration, 3) if duration else None,
        }
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "error": type(exc).__name__, "text": text}


async def roundtrip(
    cfg: dict[str, Any], phrases: dict[str, list[str]]
) -> dict[str, Any]:
    per_dialect: dict[str, Any] = {}
    async with httpx.AsyncClient(timeout=180.0) as client:
        for dialect, items in phrases.items():
            if dialect.startswith("_"):
                continue
            results = [await _roundtrip_once(client, cfg, t) for t in items]
            ok = [r for r in results if r["ok"]]
            cers = [r["cer"] for r in ok]
            per_dialect[dialect] = {
                "n": len(results),
                "ok": len(ok),
                "cer_mean": round(statistics.fmean(cers), 4) if cers else None,
                "cer_max": round(max(cers), 4) if cers else None,
                "samples": results,
            }
    return per_dialect


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round((p / 100) * (len(ordered) - 1))))
    return round(ordered[idx], 1)


async def concurrency(
    cfg: dict[str, Any], phrases: dict[str, list[str]]
) -> dict[str, Any]:
    pool = [p for k, v in phrases.items() if not k.startswith("_") for p in v]
    out: dict[str, Any] = {}
    async with httpx.AsyncClient(timeout=180.0) as client:
        for n in THRESHOLDS.get("concurrency_targets", [1, 2, 4, 8, 12]):
            batch = [pool[i % len(pool)] for i in range(n)]
            t0 = time.perf_counter()
            results = await asyncio.gather(
                *(_roundtrip_once(client, cfg, t) for t in batch)
            )
            wall = time.perf_counter() - t0
            ok = [r for r in results if r["ok"]]
            lat = [r["total_ms"] for r in ok]
            out[str(n)] = {
                "requests": n,
                "ok": len(ok),
                "error_rate": round(1 - len(ok) / n, 3),
                "wall_seconds": round(wall, 2),
                "p50_ms": _pct(lat, 50),
                "p95_ms": _pct(lat, 95),
                "throughput_rps": round(len(ok) / wall, 2) if wall else None,
            }
    return out


def _verdict(measured: float | None, threshold: float | None) -> str:
    if threshold is None:
        return "OWNER TO DECIDE"
    if measured is None:
        return "NOT MEASURED"
    return "PASS" if measured <= threshold else "FAIL"


def evaluate(
    roundtrip_result: dict[str, Any], conc_result: dict[str, Any]
) -> dict[str, Any]:
    verdicts: dict[str, Any] = {}
    for dialect, data in roundtrip_result.items():
        thr = (THRESHOLDS.get("cer_max") or {}).get(dialect)
        verdicts[f"cer_{dialect}"] = {
            "measured": data.get("cer_mean"),
            "threshold": thr,
            "verdict": _verdict(data.get("cer_mean"), thr),
        }
    all_p95 = [v["p95_ms"] for v in conc_result.values() if v.get("p95_ms") is not None]
    worst_p95 = max(all_p95) if all_p95 else None
    thr_p95 = (THRESHOLDS.get("latency_ms_max") or {}).get("p95")
    verdicts["p95_latency"] = {
        "measured": worst_p95,
        "threshold": thr_p95,
        "verdict": _verdict(worst_p95, thr_p95),
    }
    return verdicts


def run_failures() -> dict[str, Any]:
    """Run failure injection in a fresh subprocess (isolates app settings)."""
    import subprocess

    script = HERE / "failure_injection.py"
    proc = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=str(REPO / "backend"),
        check=False,
    )
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return {
            "status": "NOT MEASURED",
            "reason": "failure_injection.py did not return JSON",
            "stderr_tail": proc.stderr[-800:],
        }


def _write(out_dir: Path, payload: dict[str, Any], summary: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (out_dir / f"results_{stamp}.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out_dir / f"summary_{stamp}.md").write_text(summary, encoding="utf-8")
    print(json.dumps({"json": str(out_dir / f"results_{stamp}.json")}, indent=2))
    print(summary)


def _mock_config() -> dict[str, Any]:
    from mock_provider import serve

    server = serve(0)
    import threading

    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    return {
        "tts_url": base,
        "stt_url": base,
        "api_key": "test-key",
        "tts_model": "mock",
        "stt_model": "mock",
        "voice": "alloy",
        "_server": server,
    }


async def _main_async(args: argparse.Namespace) -> None:
    cfg = (
        _mock_config()
        if args.mock
        else {
            "tts_url": args.tts_url,
            "stt_url": args.stt_url,
            "api_key": args.api_key,
            "tts_model": args.tts_model,
            "stt_model": args.stt_model,
            "voice": args.voice,
        }
    )
    if not cfg["tts_url"] or not cfg["stt_url"]:
        raise SystemExit("provide --tts-url and --stt-url, or --mock")

    payload: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": "mock" if args.mock else "provider",
        "config": {k: v for k, v in cfg.items() if not k.startswith("_")},
    }
    summary_lines = ["# Provider evaluation summary", ""]
    summary_lines.append(f"Mode: **{payload['mode']}**")
    summary_lines.append("")

    if args.command in {"health", "all"}:
        async with httpx.AsyncClient(timeout=10.0) as client:
            payload["health"] = await health(client, cfg)
        summary_lines.append("## Health")
        for k, v in payload["health"].items():
            summary_lines.append(
                f"- {k}: healthy={v.get('healthy')} status={v.get('status')}"
            )
        summary_lines.append("")

    if args.command in {"roundtrip", "all"}:
        payload["roundtrip"] = await roundtrip(cfg, PHRASES)
        summary_lines.append("## CER (normalised, synthetic)")
        for dialect, data in payload["roundtrip"].items():
            summary_lines.append(
                f"- {dialect}: n={data['n']} ok={data['ok']} "
                f"cer_mean={data['cer_mean']} cer_max={data['cer_max']}"
            )
        summary_lines.append("")

    if args.command in {"concurrency", "resources", "all"}:
        sampler = None
        if args.command in {"resources", "all"}:
            from resource_sampler import ResourceSampler

            sampler = ResourceSampler(pid=args.provider_pid, interval=0.5)
            import threading

            sampler_result: dict[str, Any] = {}
            t = threading.Thread(
                target=lambda: sampler_result.update(
                    sampler.run_for(args.sample_seconds)
                ),
                daemon=True,
            )
            t.start()
        payload["concurrency"] = await concurrency(cfg, PHRASES)
        if sampler is not None:
            t.join(timeout=args.sample_seconds + 5)
            payload["resources"] = sampler_result
        summary_lines.append("## Concurrency")
        for n, data in payload["concurrency"].items():
            summary_lines.append(
                f"- {n} req: ok={data['ok']} p50={data['p50_ms']}ms "
                f"p95={data['p95_ms']}ms err={data['error_rate']} rps={data['throughput_rps']}"
            )
        summary_lines.append("")
        if "resources" in payload:
            summary_lines.append("## Resources")
            summary_lines.append(f"- {payload['resources']}")
            summary_lines.append("")

    if args.command in {"failures", "all"}:
        payload["failures"] = run_failures()
        summary_lines.append("## Failure injection (real adapters)")
        summary_lines.append(f"- {payload['failures'].get('status')}")
        for name, res in (payload["failures"].get("cases") or {}).items():
            summary_lines.append(f"  - {name}: {res}")
        summary_lines.append("")

    if "roundtrip" in payload and "concurrency" in payload:
        payload["verdicts"] = evaluate(payload["roundtrip"], payload["concurrency"])
        summary_lines.append("## Verdicts (against thresholds.yml)")
        for name, v in payload["verdicts"].items():
            summary_lines.append(
                f"- {name}: measured={v['measured']} threshold={v['threshold']} "
                f"=> **{v['verdict']}**"
            )
        summary_lines.append("")

    _write(Path(args.out_dir), payload, "\n".join(summary_lines))
    if "_server" in cfg:
        cfg["_server"].shutdown()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "command",
        choices=["health", "roundtrip", "concurrency", "resources", "failures", "all"],
    )
    p.add_argument("--mock", action="store_true", help="use the bundled mock provider")
    p.add_argument("--tts-url", default="")
    p.add_argument("--stt-url", default="")
    p.add_argument("--api-key", default="")
    p.add_argument("--tts-model", default="")
    p.add_argument("--stt-model", default="")
    p.add_argument("--voice", default="")
    p.add_argument("--provider-pid", type=int, default=None)
    p.add_argument("--sample-seconds", type=float, default=10.0)
    p.add_argument("--out-dir", default=str(HERE / "results"))
    asyncio.run(_main_async(p.parse_args()))


if __name__ == "__main__":
    main()
