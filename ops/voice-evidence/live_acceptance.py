#!/usr/bin/env python3
"""Live STT/TTS acceptance against a running OpenAI-compatible provider.

Run from the repository root.  The provider is normally VoiceStudio desktop:

    http://127.0.0.1:3900/v1

The script:

1.  checks ``GET /v1/models`` and ``GET /v1/audio/voices``,
2.  synthesises a fixed Arabic phrase with the configured TTS model,
3.  transcribes the generated audio back with the configured STT model,
4.  exercises the application's own provider adapters
    (``OpenAISTTProvider`` / ``OpenAITTSProvider``) against the live
    endpoint, and
5.  writes a JSON report next to this file.

Usage::

    python3 ops/voice-evidence/live_acceptance.py \
        --base-url http://127.0.0.1:3900/v1 \
        --stt-model whisper-1 \
        --tts-model tts-1 \
        --voice alloy

Exit code 0 means every gate passed; 1 means at least one failed.
The report is evidence: it records the exact provider, model, latency,
audio size and transcript text.  It does not claim a production
deployment.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
import uuid
import wave
from datetime import UTC, datetime
from pathlib import Path

ARABIC_PHRASE = "مرحبا بكم، هذه رسالة تجريبية للصوت العربي في مركز الاتصال."


def wav_info(path: Path) -> dict:
    with wave.open(str(path), "rb") as handle:
        frames = handle.getnframes()
        rate = handle.getframerate()
        channels = handle.getnchannels()
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "sample_rate": rate,
        "channels": channels,
        "seconds": round(frames / rate, 3),
    }


def word_overlap(a: str, b: str) -> float:
    """Jaccard word overlap — a conservative similarity, not an accuracy claim."""
    words_a = set(a.split())
    words_b = set(b.split())
    if not words_a and not words_b:
        return 1.0
    return len(words_a & words_b) / len(words_a | words_b)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:3900/v1")
    parser.add_argument("--stt-model", default="whisper-1")
    parser.add_argument("--tts-model", default="tts-1")
    parser.add_argument("--voice", default="alloy")
    parser.add_argument(
        "--tts-format", default="wav", choices=["wav", "mp3", "opus", "aac", "flac"]
    )
    parser.add_argument(
        "--report",
        default=str(Path(__file__).resolve().parent / "artifacts" / "live_acceptance.json"),
    )
    args = parser.parse_args()
    api_key = os.environ.get("VOICE_PROVIDER_API_KEY", "").strip()

    # ------------------------------------------------------------------
    # Make sure the backend is importable.
    # ------------------------------------------------------------------
    backend = Path(__file__).resolve().parents[2] / "backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))

    # The import order below is intentional: third-party first, then app
    # modules, which are importable only after the ``sys.path`` insert.
    import httpx

    from app.core import config as app_config
    from app.voice.providers import AudioFrame, OpenAISTTProvider, OpenAITTSProvider

    base = args.base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)

    report: dict = {
        "generated_at": datetime.now(UTC).isoformat(),
        "provider": "openai-compatible (VoiceStudio desktop 0.5.8, local)",
        "base_url": base,
        "stt_model": args.stt_model,
        "tts_model": args.tts_model,
        "voice": args.voice,
        "tts_format": args.tts_format,
        "arabic_phrase": ARABIC_PHRASE,
        "gates": {},
        "passed": True,
    }

    def gate(name: str, ok: bool, **extra) -> None:
        report["gates"][name] = {"ok": ok, **extra}
        if not ok:
            report["passed"] = False
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")

    # ------------------------------------------------------------------
    # Gate 1 — provider health
    # ------------------------------------------------------------------
    # The whole script is an ``async`` wrapper around synchronous httpx
    # probes, which is deliberate: the probes are one-shot and the script is
    # not production code.  Ruff's ASYNC210 rule is intentionally not
    # selected in this repository (see [tool.ruff.lint] in
    # ``backend/pyproject.toml``).
    try:
        health = httpx.get(f"{base}/models", headers=headers, timeout=15.0)  # noqa: ASYNC210
    except Exception as exc:  # noqa: BLE001
        gate("provider_health", False, error=f"{type(exc).__name__}: {exc}")
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        return 1
    gate("provider_health", health.status_code == 200, status_code=health.status_code)
    if health.status_code != 200:
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        return 1

    try:
        voices_response = httpx.get(  # noqa: ASYNC210
            f"{base}/audio/voices", headers=headers, timeout=15.0
        )
        voice_ids = [v.get("voice_id") for v in voices_response.json().get("voices", [])]
    except Exception as exc:  # noqa: BLE001
        voice_ids = []
        print(f"[warn] voices endpoint: {type(exc).__name__}", file=sys.stderr)
    gate(
        "tts_voice_available",
        args.voice in voice_ids,
        requested=args.voice,
        available=voice_ids[:10],
    )

    # ------------------------------------------------------------------
    # Gate 2 — live TTS
    # ------------------------------------------------------------------
    tts_path = report_path.parent / "live_tts_arabic.wav"
    tts_ok = False
    tts_latency = None
    started = time.perf_counter()
    try:
        response = httpx.post(  # noqa: ASYNC210
            f"{base}/audio/speech",
            json={
                "model": args.tts_model,
                "input": ARABIC_PHRASE,
                "voice": args.voice,
                "response_format": args.tts_format,
            },
            headers=headers,
            timeout=300.0,
        )
        tts_latency = round(time.perf_counter() - started, 2)
        if response.status_code == 200 and response.content:
            tts_path.write_bytes(response.content)
            tts_ok = True
        else:
            print(
                f"[warn] TTS HTTP {response.status_code}: {response.text[:200]}",
                file=sys.stderr,
            )
    except Exception as exc:  # noqa: BLE001
        tts_latency = round(time.perf_counter() - started, 2)
        print(f"[warn] TTS request failed: {type(exc).__name__}: {exc}", file=sys.stderr)

    tts_info = wav_info(tts_path) if tts_ok and tts_path.exists() else None
    gate("tts_synthesis", tts_ok, latency_seconds=tts_latency, audio=tts_info)

    # ------------------------------------------------------------------
    # Gate 3 — live STT (transcribe the TTS output back)
    # ------------------------------------------------------------------
    stt_ok = False
    stt_text = None
    stt_latency = None
    similarity = None
    if tts_ok and tts_path.exists():
        started = time.perf_counter()
        try:
            stt_response = httpx.post(  # noqa: ASYNC210
                f"{base}/audio/transcriptions",
                files={"file": ("probe.wav", tts_path.read_bytes(), "audio/wav")},
                data={"model": args.stt_model, "language": "ar"},
                headers=headers,
                timeout=300.0,
            )
            stt_latency = round(time.perf_counter() - started, 2)
            if stt_response.status_code == 200:
                body = stt_response.json()
                stt_text = body.get("text", "")
                similarity = round(word_overlap(ARABIC_PHRASE, stt_text), 3)
                stt_ok = bool(stt_text.strip())
            else:
                msg = f"[warn] STT HTTP {stt_response.status_code}: {stt_response.text[:200]}"
                print(msg, file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            stt_latency = round(time.perf_counter() - started, 2)
            print(
                f"[warn] STT request failed: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )

    gate(
        "stt_transcription",
        stt_ok,
        latency_seconds=stt_latency,
        transcript=stt_text,
        word_overlap_with_source=similarity,
    )

    # ------------------------------------------------------------------
    # Gate 4 — application adapters against the live endpoint
    # ------------------------------------------------------------------
    s = app_config.settings
    s.VOICE_STT_PROVIDER = "openai"
    s.VOICE_TTS_PROVIDER = "openai"
    s.VOICE_STT_URL = base
    s.VOICE_TTS_URL = base
    s.VOICE_STT_MODEL = args.stt_model
    s.VOICE_TTS_MODEL = args.tts_model
    s.VOICE_TTS_VOICE = args.voice
    s.VOICE_PROVIDER_API_KEY = api_key
    s.VOICE_TTS_FORMAT = args.tts_format

    # 4a — app STT adapter: 1 s of silence; empty result is expected.
    app_stt_ok = False
    app_stt_text = ""
    app_stt_latency = None
    try:
        provider = OpenAISTTProvider()
        silence = b"\x00\x00" * s.VOICE_STT_SAMPLE_RATE
        await provider.push(AudioFrame(seq=1, data=silence, timestamp_ms=0))
        started = time.perf_counter()
        event = await provider.finalize(uuid.uuid4())
        app_stt_latency = round(time.perf_counter() - started, 2)
        app_stt_text = event.text if event else ""
        app_stt_ok = True
    except Exception as exc:  # noqa: BLE001
        app_stt_latency = round(time.perf_counter() - started, 2) if "started" in dir() else None
        app_stt_text = f"error: {type(exc).__name__}"
    gate(
        "app_stt_adapter",
        app_stt_ok,
        latency_seconds=app_stt_latency,
        transcript=app_stt_text,
        note="1 s of silence; empty result is expected and accepted",
    )

    # 4b — app TTS adapter on the Arabic phrase.
    app_tts_ok = False
    app_tts_latency = None
    app_tts_bytes = 0
    if tts_ok:
        provider = OpenAITTSProvider()
        started = time.perf_counter()
        chunks: list[bytes] = []
        try:
            async for chunk in provider.synthesize(
                ARABIC_PHRASE,
                language="ar",
                voice=args.voice,
                generation_id=uuid.uuid4(),
            ):
                chunks.append(chunk)
            app_tts_latency = round(time.perf_counter() - started, 2)
            app_tts_bytes = sum(len(c) for c in chunks)
            app_tts_ok = app_tts_bytes > 0
        except Exception as exc:  # noqa: BLE001
            app_tts_latency = round(time.perf_counter() - started, 2)
            print(
                f"[warn] app TTS adapter failed: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )

    gate(
        "app_tts_adapter",
        app_tts_ok,
        latency_seconds=app_tts_latency,
        audio_bytes=app_tts_bytes,
    )

    # ------------------------------------------------------------------
    # Save report
    # ------------------------------------------------------------------
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nreport: {report_path}")
    if tts_info:
        print(f"audio:  {tts_info['path']} ({tts_info['bytes']} bytes, {tts_info['seconds']}s)")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
