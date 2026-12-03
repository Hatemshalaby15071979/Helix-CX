"""Provider-neutral voice interfaces (P5.1).

No vendor logic reaches the Supervisor or specialists. Providers are selected by
validated configuration; the default adapters are disabled and fail closed.
"""

from __future__ import annotations

import io
import uuid
import wave
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol

import httpx

from app.core.config import settings

SUPPORTED_STT_PROVIDERS = frozenset({"disabled", "http", "openai"})
SUPPORTED_TTS_PROVIDERS = frozenset({"disabled", "http", "openai"})


def _client(*, timeout: float) -> httpx.AsyncClient:
    """Single seam for tests; never injects credentials into URLs."""
    return httpx.AsyncClient(timeout=timeout)


def _auth_headers() -> dict[str, str]:
    key = settings.VOICE_PROVIDER_API_KEY.strip()
    return {"Authorization": f"Bearer {key}"} if key else {}


def _pcm16_wav(pcm: bytes, sample_rate: int) -> bytes:
    """Wrap raw little-endian mono PCM16 frames in a WAV container."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


class VoiceError(Exception):
    """Base voice failure with a stable code."""

    code = "voice_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class VoiceProviderError(VoiceError):
    code = "provider_error"


class VoiceDisabledError(VoiceError):
    code = "provider_disabled"


class VoiceConfigError(VoiceError):
    code = "provider_config"


@dataclass(frozen=True)
class DataHandling:
    """Operator-declared provider data handling metadata (no secrets)."""

    region: str
    retention_policy: str
    stores_audio: bool = False


@dataclass(frozen=True)
class AudioFrame:
    seq: int
    data: bytes
    timestamp_ms: int
    sample_rate: int = 16000
    channels: int = 1


@dataclass(frozen=True)
class TranscriptionEvent:
    kind: Literal["partial", "final"]
    text: str
    turn_id: uuid.UUID
    provider: str
    language: str | None = None
    confidence: float | None = None


@dataclass(frozen=True)
class VADResult:
    speech: bool
    energy: float
    timestamp_ms: int


@dataclass(frozen=True)
class ProviderHealth:
    healthy: bool
    detail: str


class SpeechToTextProvider(Protocol):
    provider_id: str
    data_handling: DataHandling

    async def push(self, frame: AudioFrame) -> list[TranscriptionEvent]: ...
    async def finalize(self, turn_id: uuid.UUID) -> TranscriptionEvent | None: ...
    async def cancel(self) -> None: ...
    async def health(self) -> ProviderHealth: ...


class TextToSpeechProvider(Protocol):
    provider_id: str
    data_handling: DataHandling

    def synthesize(
        self, text: str, *, language: str, voice: str, generation_id: uuid.UUID
    ) -> AsyncIterator[bytes]: ...
    async def cancel(self, generation_id: uuid.UUID) -> None: ...
    async def health(self) -> ProviderHealth: ...


# ---------------------------------------------------------------------------
# Disabled (fail-closed) adapters
# ---------------------------------------------------------------------------


class DisabledSTTProvider:
    provider_id = "disabled"
    data_handling = DataHandling(region="", retention_policy="", stores_audio=False)

    async def push(self, frame: AudioFrame) -> list[TranscriptionEvent]:
        raise VoiceDisabledError("stt provider is not configured")

    async def finalize(self, turn_id: uuid.UUID) -> TranscriptionEvent | None:
        raise VoiceDisabledError("stt provider is not configured")

    async def cancel(self) -> None:
        return None

    async def health(self) -> ProviderHealth:
        return ProviderHealth(healthy=False, detail="disabled")


class DisabledTTSProvider:
    provider_id = "disabled"
    data_handling = DataHandling(region="", retention_policy="", stores_audio=False)

    async def synthesize(self, text, *, language, voice, generation_id):
        raise VoiceDisabledError("tts provider is not configured")
        yield b""  # pragma: no cover - makes this an async generator

    async def cancel(self, generation_id: uuid.UUID) -> None:
        return None

    async def health(self) -> ProviderHealth:
        return ProviderHealth(healthy=False, detail="disabled")


# ---------------------------------------------------------------------------
# Configurable HTTP adapters (generic, no vendor-specific logic)
# ---------------------------------------------------------------------------


class HTTPSTTProvider:
    """Generic HTTP STT adapter; endpoint and model supplied by operator config."""

    provider_id = "http"

    def __init__(self) -> None:
        if not settings.VOICE_STT_URL:
            raise VoiceConfigError("VOICE_STT_URL is required for the http STT provider")
        self.url = settings.VOICE_STT_URL.rstrip("/")
        self.model = settings.VOICE_STT_MODEL
        self.data_handling = DataHandling(
            region=settings.VOICE_DATA_REGION,
            retention_policy=settings.VOICE_PROVIDER_RETENTION_POLICY,
            stores_audio=settings.VOICE_STORE_AUDIO,
        )
        self._buffer: list[bytes] = []

    async def push(self, frame: AudioFrame) -> list[TranscriptionEvent]:
        self._buffer.append(frame.data)
        return []  # provider may expose streaming later; no fabricated partials

    async def finalize(self, turn_id: uuid.UUID) -> TranscriptionEvent | None:
        payload = {"model": self.model, "audio": b"".join(self._buffer).hex()}
        self._buffer.clear()
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(f"{self.url}/transcribe", json=payload)
                response.raise_for_status()
                body = response.json()
        except Exception as exc:  # noqa: BLE001 - never leak raw provider text
            raise VoiceProviderError(f"stt request failed: {type(exc).__name__}") from exc
        text = str(body.get("text", ""))
        if not text.strip():
            return None
        return TranscriptionEvent(
            kind="final",
            text=text[:4000],
            turn_id=turn_id,
            provider=self.provider_id,
            language=body.get("language"),
            confidence=body.get("confidence"),
        )

    async def cancel(self) -> None:
        self._buffer.clear()

    async def health(self) -> ProviderHealth:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(f"{self.url}/health")
                return ProviderHealth(healthy=r.status_code == 200, detail=f"http {r.status_code}")
        except httpx.HTTPError as exc:
            return ProviderHealth(healthy=False, detail=type(exc).__name__)


class HTTPTTSProvider:
    """Generic HTTP TTS adapter; endpoint and voice supplied by operator config."""

    provider_id = "http"

    def __init__(self) -> None:
        if not settings.VOICE_TTS_URL:
            raise VoiceConfigError("VOICE_TTS_URL is required for the http TTS provider")
        self.url = settings.VOICE_TTS_URL.rstrip("/")
        self.model = settings.VOICE_TTS_MODEL
        self.voice = settings.VOICE_TTS_VOICE
        self.data_handling = DataHandling(
            region=settings.VOICE_DATA_REGION,
            retention_policy=settings.VOICE_PROVIDER_RETENTION_POLICY,
            stores_audio=settings.VOICE_STORE_AUDIO,
        )

    async def synthesize(self, text, *, language, voice, generation_id):
        payload = {
            "text": text,
            "language": language,
            "voice": voice or self.voice,
            "model": self.model,
            "generation_id": str(generation_id),
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(f"{self.url}/synthesize", json=payload)
                response.raise_for_status()
                body = response.json()
        except Exception as exc:  # noqa: BLE001 - never leak raw provider text
            raise VoiceProviderError(f"tts request failed: {type(exc).__name__}") from exc
        audio = body.get("audio_b64", "")
        if not isinstance(audio, str) or not audio:
            raise VoiceProviderError("tts response contained no audio")
        import base64

        yield base64.b64decode(audio)

    async def cancel(self, generation_id: uuid.UUID) -> None:
        # Stateless adapter: generation ids are enforced by the session layer,
        # so stale chunks are dropped before playback.
        return None

    async def health(self) -> ProviderHealth:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(f"{self.url}/health")
                return ProviderHealth(healthy=r.status_code == 200, detail=f"http {r.status_code}")
        except httpx.HTTPError as exc:
            return ProviderHealth(healthy=False, detail=type(exc).__name__)


# ---------------------------------------------------------------------------
# OpenAI-compatible adapters (VoiceStudio, faster-whisper servers, OpenAI)
# ---------------------------------------------------------------------------


class OpenAISTTProvider:
    """OpenAI-compatible ``/audio/transcriptions`` adapter.

    Incoming frames are raw PCM16 mono. They are wrapped in a WAV container at
    ``VOICE_STT_SAMPLE_RATE`` because the HTTP endpoint expects a container, not
    bare PCM. The operator supplies the endpoint, model and optional key.
    """

    provider_id = "openai"

    def __init__(self) -> None:
        if not settings.VOICE_STT_URL:
            raise VoiceConfigError("VOICE_STT_URL is required for the openai STT provider")
        if not settings.VOICE_STT_MODEL:
            raise VoiceConfigError("VOICE_STT_MODEL is required for the openai STT provider")
        self.url = settings.VOICE_STT_URL.rstrip("/")
        self.model = settings.VOICE_STT_MODEL
        self.sample_rate = settings.VOICE_STT_SAMPLE_RATE
        self.data_handling = DataHandling(
            region=settings.VOICE_DATA_REGION,
            retention_policy=settings.VOICE_PROVIDER_RETENTION_POLICY,
            stores_audio=settings.VOICE_STORE_AUDIO,
        )
        self._buffer: list[bytes] = []

    async def push(self, frame: AudioFrame) -> list[TranscriptionEvent]:
        self._buffer.append(frame.data)
        return []  # no fabricated partials

    async def finalize(self, turn_id: uuid.UUID) -> TranscriptionEvent | None:
        pcm = b"".join(self._buffer)
        self._buffer.clear()
        if not pcm:
            return None
        wav = _pcm16_wav(pcm, self.sample_rate)
        files = {"file": ("turn.wav", wav, "audio/wav")}
        data = {"model": self.model, "response_format": "json"}
        try:
            async with _client(timeout=120.0) as client:
                response = await client.post(
                    f"{self.url}/audio/transcriptions",
                    headers=_auth_headers(),
                    files=files,
                    data=data,
                )
                response.raise_for_status()
                body = response.json()
        except Exception as exc:  # noqa: BLE001 - never leak raw provider text
            raise VoiceProviderError(f"stt request failed: {type(exc).__name__}") from exc
        text = str(body.get("text", "")).strip()
        if not text:
            return None
        language = body.get("language")
        return TranscriptionEvent(
            kind="final",
            text=text[:4000],
            turn_id=turn_id,
            provider=self.provider_id,
            language=language if language in {"ar", "en"} else None,
            confidence=None,
        )

    async def cancel(self) -> None:
        self._buffer.clear()

    async def health(self) -> ProviderHealth:
        try:
            async with _client(timeout=5.0) as client:
                r = await client.get(f"{self.url}/models", headers=_auth_headers())
                return ProviderHealth(healthy=r.status_code == 200, detail=f"http {r.status_code}")
        except httpx.HTTPError as exc:
            return ProviderHealth(healthy=False, detail=type(exc).__name__)


class OpenAITTSProvider:
    """OpenAI-compatible ``/audio/speech`` adapter with streamed output.

    The response is raw audio in ``VOICE_TTS_FORMAT``. Operator config supplies
    the endpoint, model and voice; nothing is defaulted silently.
    """

    provider_id = "openai"

    def __init__(self) -> None:
        if not settings.VOICE_TTS_URL:
            raise VoiceConfigError("VOICE_TTS_URL is required for the openai TTS provider")
        if not settings.VOICE_TTS_MODEL:
            raise VoiceConfigError("VOICE_TTS_MODEL is required for the openai TTS provider")
        if not settings.VOICE_TTS_VOICE:
            raise VoiceConfigError("VOICE_TTS_VOICE is required for the openai TTS provider")
        self.url = settings.VOICE_TTS_URL.rstrip("/")
        self.model = settings.VOICE_TTS_MODEL
        self.voice = settings.VOICE_TTS_VOICE
        self.response_format = settings.VOICE_TTS_FORMAT
        self.data_handling = DataHandling(
            region=settings.VOICE_DATA_REGION,
            retention_policy=settings.VOICE_PROVIDER_RETENTION_POLICY,
            stores_audio=settings.VOICE_STORE_AUDIO,
        )

    async def synthesize(self, text, *, language, voice, generation_id):
        payload = {
            "model": self.model,
            "input": text,
            "voice": voice or self.voice,
            "response_format": self.response_format,
        }
        try:
            async with _client(timeout=180.0) as client:
                async with client.stream(
                    "POST",
                    f"{self.url}/audio/speech",
                    headers=_auth_headers(),
                    json=payload,
                ) as response:
                    response.raise_for_status()
                    audio = bytearray()
                    async for chunk in response.aiter_bytes():
                        if not chunk:
                            continue
                        audio.extend(chunk)
                    if not audio:
                        raise VoiceProviderError("tts response contained no audio")
                    content_length = response.headers.get("content-length")
                    content_encoding = response.headers.get("content-encoding")
                    if content_length is not None and not content_encoding:
                        try:
                            expected_length = int(content_length)
                        except ValueError as exc:
                            raise VoiceProviderError(
                                "tts response had invalid content length"
                            ) from exc
                        if len(audio) != expected_length:
                            raise VoiceProviderError("tts response was truncated")
                    if self.response_format.lower() == "wav":
                        if len(audio) < 12 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
                            raise VoiceProviderError("tts response was not a valid wav file")
                        riff_length = int.from_bytes(audio[4:8], "little") + 8
                        if riff_length != len(audio):
                            raise VoiceProviderError("tts response was truncated")
        except Exception as exc:  # noqa: BLE001 - never leak raw provider text
            if isinstance(exc, VoiceProviderError):
                raise
            raise VoiceProviderError(f"tts request failed: {type(exc).__name__}") from exc
        # Keep the provider response atomic: callers see no partial audio if
        # the response is empty or truncated.
        yield bytes(audio)

    async def cancel(self, generation_id: uuid.UUID) -> None:
        # Stateless adapter: the session layer drops stale chunks.
        return None

    async def health(self) -> ProviderHealth:
        try:
            async with _client(timeout=5.0) as client:
                r = await client.get(f"{self.url}/models", headers=_auth_headers())
                return ProviderHealth(healthy=r.status_code == 200, detail=f"http {r.status_code}")
        except httpx.HTTPError as exc:
            return ProviderHealth(healthy=False, detail=type(exc).__name__)


def build_stt_provider() -> SpeechToTextProvider:
    provider = settings.VOICE_STT_PROVIDER.strip().lower()
    if provider not in SUPPORTED_STT_PROVIDERS:
        raise VoiceConfigError(f"unsupported STT provider: {provider}")
    if provider == "http":
        return HTTPSTTProvider()
    if provider == "openai":
        return OpenAISTTProvider()
    return DisabledSTTProvider()


def build_tts_provider() -> TextToSpeechProvider:
    provider = settings.VOICE_TTS_PROVIDER.strip().lower()
    if provider not in SUPPORTED_TTS_PROVIDERS:
        raise VoiceConfigError(f"unsupported TTS provider: {provider}")
    if provider == "http":
        return HTTPTTSProvider()
    if provider == "openai":
        return OpenAITTSProvider()
    return DisabledTTSProvider()


__all__ = [
    "AudioFrame",
    "TranscriptionEvent",
    "VADResult",
    "ProviderHealth",
    "DataHandling",
    "VoiceError",
    "VoiceProviderError",
    "VoiceDisabledError",
    "VoiceConfigError",
    "SpeechToTextProvider",
    "TextToSpeechProvider",
    "DisabledSTTProvider",
    "DisabledTTSProvider",
    "HTTPSTTProvider",
    "HTTPTTSProvider",
    "OpenAISTTProvider",
    "OpenAITTSProvider",
    "build_stt_provider",
    "build_tts_provider",
]
