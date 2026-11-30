"""Local energy-based VAD and conversational turn detection (P5.5).

Provider-neutral: operates on PCM16 mono frames, no vendor SDK or vendor-specific
behaviour. Thresholds come from validated configuration.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

from app.core.config import settings
from app.voice.providers import AudioFrame, VADResult


@dataclass(frozen=True)
class TurnDecision:
    end_of_turn: bool
    reason: str = ""


class EnergyVAD:
    """Simple RMS-based voice activity detector with hysteresis."""

    def __init__(self, threshold_dbfs: float = -42.0, hangover_ms: int = 250) -> None:
        self.threshold_dbfs = threshold_dbfs
        self.hangover_ms = hangover_ms
        self._last_speech_ms = -10_000

    def feed(self, frame: AudioFrame) -> VADResult:
        data = frame.data
        if len(data) < 2:
            return VADResult(speech=False, energy=0.0, timestamp_ms=frame.timestamp_ms)
        count = len(data) // 2
        samples = struct.unpack(f"<{count}h", data[: count * 2])
        energy = math.sqrt(sum(s * s for s in samples) / count) if count else 0.0
        dbfs = 20 * math.log10(max(energy, 1.0) / 32768.0)
        speech = dbfs > self.threshold_dbfs
        if speech:
            self._last_speech_ms = frame.timestamp_ms
        elif frame.timestamp_ms - self._last_speech_ms <= self.hangover_ms:
            speech = True  # hangover prevents clipped word endings
        return VADResult(speech=speech, energy=round(dbfs, 2), timestamp_ms=frame.timestamp_ms)


class TurnDetector:
    """End-of-turn detection from VAD results and utterance limits."""

    def __init__(self) -> None:
        self.silence_threshold_ms = settings.VOICE_SILENCE_THRESHOLD_MS
        self.max_utterance_ms = settings.VOICE_MAX_UTTERANCE_SECONDS * 1000
        self.no_speech_timeout_ms = settings.VOICE_NO_SPEECH_TIMEOUT_SECONDS * 1000
        self._speech_start_ms: int | None = None
        self._silence_start_ms: int | None = None
        self._heard_speech = False

    def reset(self) -> None:
        self._speech_start_ms = None
        self._silence_start_ms = None
        self._heard_speech = False

    def feed(self, vad: VADResult) -> TurnDecision:
        now = vad.timestamp_ms
        if vad.speech:
            if self._speech_start_ms is None:
                self._speech_start_ms = now
            self._heard_speech = True
            self._silence_start_ms = None
            if now - self._speech_start_ms >= self.max_utterance_ms:
                self.reset()
                return TurnDecision(end_of_turn=True, reason="max_utterance")
            return TurnDecision(end_of_turn=False)

        if self._silence_start_ms is None:
            self._silence_start_ms = now

        if self._heard_speech and now - self._silence_start_ms >= self.silence_threshold_ms:
            self.reset()
            return TurnDecision(end_of_turn=True, reason="silence")

        if not self._heard_speech and now - self._silence_start_ms >= self.no_speech_timeout_ms:
            self.reset()
            return TurnDecision(end_of_turn=True, reason="no_speech")
        return TurnDecision(end_of_turn=False)


__all__ = ["EnergyVAD", "TurnDetector", "TurnDecision"]
