"""Text-to-speech service: validated text only, generation-scoped output (P5.7)."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Callable

from app.voice.providers import TextToSpeechProvider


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
        first_chunk = True
        try:
            async for chunk in self.provider.synthesize(
                text, language=language, voice=voice, generation_id=generation_id
            ):
                if not is_current():
                    break  # barge-in: never emit stale audio
                if first_chunk:
                    VOICE_TTS_LATENCY.labels(outcome="first_chunk").observe(
                        time.perf_counter() - started
                    )
                    first_chunk = False
                yield chunk
        except Exception:  # noqa: BLE001 - stable code, never raw exception to output
            VOICE_TTS_ERRORS.labels(outcome="synthesis_failed").inc()
            raise

    async def cancel(self, generation_id: uuid.UUID) -> None:
        await self.provider.cancel(generation_id)


__all__ = ["TTSService"]
