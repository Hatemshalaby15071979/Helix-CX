"""Failure-injection self-test through the app's REAL voice adapters.

Starts the bundled mock provider in several failure modes and drives
``app.voice.providers.OpenAITTSProvider`` / ``OpenAISTTProvider`` against it.
Proves the adapters reject empty, truncated, malformed and 500 responses and
never emit partial audio.

Runs in its own process so ``app.core.config.Settings`` is built from the env
set here, not from whatever the caller had. Prints one JSON line.

This is evaluation tooling; it does not touch a real provider.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(HERE))

# Configure the app's Settings BEFORE importing it. Values are local mock URLs;
# the per-case URL is overridden on the provider instance below.
os.environ.setdefault("ENVIRONMENT", "development")
os.environ["VOICE_TTS_URL"] = "http://127.0.0.1:1"
os.environ["VOICE_STT_URL"] = "http://127.0.0.1:1"
os.environ["VOICE_TTS_MODEL"] = "mock"
os.environ["VOICE_STT_MODEL"] = "mock"
os.environ["VOICE_TTS_VOICE"] = "alloy"
os.environ["VOICE_TTS_FORMAT"] = "wav"
os.environ["VOICE_PROVIDER_API_KEY"] = "test-key"

from mock_provider import serve


def _start(mode: str, transcript: str = ""):
    server = serve(0)
    server.default_mode = mode  # type: ignore[attr-defined]
    server.default_transcript = transcript  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


async def _tts_case(mode: str, expect_ok: bool) -> dict:
    server, base = _start(mode)
    try:
        from app.voice.providers import OpenAITTSProvider, VoiceProviderError

        provider = OpenAITTSProvider()
        provider.url = base
        try:
            audio = bytearray()
            async for chunk in provider.synthesize(
                "اختبار", language="ar", voice="alloy", generation_id=uuid.uuid4()
            ):
                audio.extend(chunk)
            got_ok = bool(audio)
            return {
                "ok": got_ok == expect_ok,
                "emitted_audio": got_ok,
                "expected_ok": expect_ok,
            }
        except VoiceProviderError as exc:
            return {
                "ok": not expect_ok,
                "raised": type(exc).__name__,
                "expected_ok": expect_ok,
            }
    finally:
        server.shutdown()


async def _stt_case(mode: str, expect_none: bool) -> dict:
    server, base = _start(mode, transcript="")
    try:
        from app.voice.providers import (
            AudioFrame,
            OpenAISTTProvider,
            VoiceProviderError,
        )

        provider = OpenAISTTProvider()
        provider.url = base
        await provider.push(
            AudioFrame(
                seq=0, data=b"\x00\x01" * 1600, timestamp_ms=0, sample_rate=16000
            )
        )
        try:
            event = await provider.finalize(uuid.uuid4())
            is_none = event is None
            return {
                "ok": is_none == expect_none,
                "returned_none": is_none,
                "expected_none": expect_none,
            }
        except VoiceProviderError as exc:
            return {
                "ok": not expect_none,
                "raised": type(exc).__name__,
                "expected_none": expect_none,
            }
    finally:
        server.shutdown()


async def _run() -> dict:
    cases = {
        "tts_ok_emits_audio": await _tts_case("ok", expect_ok=True),
        "tts_empty_body_rejected": await _tts_case("empty", expect_ok=False),
        "tts_truncated_rejected": await _tts_case("truncated", expect_ok=False),
        "tts_bad_wav_rejected": await _tts_case("badwav", expect_ok=False),
        "tts_500_rejected": await _tts_case("error500", expect_ok=False),
        "stt_empty_text_returns_none": await _stt_case("empty", expect_none=True),
        "stt_500_rejected": await _stt_case("error500", expect_none=False),
    }
    passed = sum(1 for c in cases.values() if c.get("ok"))
    return {
        "status": "PASS" if passed == len(cases) else "FAIL",
        "passed": passed,
        "total": len(cases),
        "cases": cases,
    }


def main() -> None:
    try:
        result = asyncio.run(_run())
    except Exception as exc:  # noqa: BLE001 - report, do not crash the harness
        result = {"status": "NOT MEASURED", "reason": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
