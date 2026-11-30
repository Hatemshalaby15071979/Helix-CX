"""Speech-to-text service with untrusted-transcript handling (P5.4/P5.5)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.voice.providers import (
    AudioFrame,
    SpeechToTextProvider,
    TranscriptionEvent,
    VoiceProviderError,
)
from app.voice.vad import EnergyVAD, TurnDetector, TurnDecision


@dataclass(frozen=True)
class FinalTranscript:
    text: str
    language: str
    turn_id: uuid.UUID
    confidence: float | None
    provider: str
    injection_blocked: bool
    detail: str = ""


class STTService:
    """Bridges audio frames, VAD/turn detection and the configured STT provider."""

    def __init__(self, provider: SpeechToTextProvider) -> None:
        self.provider = provider
        self.vad = EnergyVAD()
        self.turn_detector = TurnDetector()

    async def push(self, frame: AudioFrame) -> tuple[list[TranscriptionEvent], TurnDecision]:
        """Feed one audio frame; return STT events and a turn decision."""
        vad = self.vad.feed(frame)
        decision = self.turn_detector.feed(vad)
        events = await self.provider.push(frame)
        return events, decision

    async def finalize(self, turn_id: uuid.UUID, *, language: str = "ar") -> FinalTranscript | None:
        """Finalize a turn and scan the transcript as untrusted user input."""
        event = await self.provider.finalize(turn_id)
        if event is None or not event.text.strip():
            return None
        from app.services.prompt_security import scan_untrusted_text

        scan = scan_untrusted_text(event.text[:4000], source="voice_transcript")
        detected_language = event.language or language
        return FinalTranscript(
            text=event.text[:4000],
            language=detected_language if detected_language in {"ar", "en"} else language,
            turn_id=turn_id,
            confidence=event.confidence,
            provider=self.provider.provider_id,
            injection_blocked=bool(scan.blocking),
            detail="prompt_injection" if scan.blocking else "",
        )

    async def cancel(self) -> None:
        await self.provider.cancel()
        self.turn_detector.reset()


__all__ = ["STTService", "FinalTranscript"]
