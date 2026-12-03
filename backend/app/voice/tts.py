"""Text-to-speech service: validated text only, generation-scoped output (P5.7)."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Callable

from app.resilience.circuit_breaker import get_breaker
from app.voice.providers import TextToSpeechProvider, VoiceProviderError


class TTSService:
    """Streams audio for one response generation and drops stale chunks."""

    def __init__(self, provider: TextToSpeechProvider) -> None:
        self.provider = provider

    async def stream(
        self,
        text: str,
        *,
        language: str,
        voice: str,
        generation_id: uuid.UUID,
        is_current: Callable[[], bool],
    ) -> AsyncIterator[bytes]:
        """Yield audio chunks only while this generation is still current."""
        from app.observability.voice_metrics import VOICE_TTS_ERRORS, VOICE_TTS_LATENCY

        started = time.perf_counter()

        async def synthesize_all() -> list[bytes]:
            chunks = [
                chunk
                async for chunk in self.provider.synthesize(
                    text, language=language, voice=voice, generation_id=generation_id
                )
                if chunk
            ]
            if not chunks:
                raise VoiceProviderError("tts provider returned no audio")
            return chunks

        try:
            provider_id = getattr(self.provider, "provider_id", "unknown")
            chunks = await get_breaker(f"voice-tts-{provider_id}").call(synthesize_all)
            first_chunk = True
            for chunk in chunks:
                if not is_current():
                    break  # barge-in: never emit stale audio
                if first_chunk:
                    VOICE_TTS_LATENCY.labels(outcome="first_chunk").observe(
                        time.perf_counter() - started
                    )
                    first_chunk = False
                yield chunk
        except Exception as exc:  # noqa: BLE001 - stable code, never raw exception to output
            VOICE_TTS_ERRORS.labels(outcome="synthesis_failed").inc()
            if isinstance(exc, VoiceProviderError):
                raise
            raise VoiceProviderError(f"tts synthesis failed: {type(exc).__name__}") from exc

    async def cancel(self, generation_id: uuid.UUID) -> None:
        await self.provider.cancel(generation_id)


__all__ = ["TTSService"]
