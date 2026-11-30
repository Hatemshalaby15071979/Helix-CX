"""Low-cardinality voice metrics (P5.10).

Labels are bounded enums only: no tenant ids, conversation ids, transcripts or secrets.
"""

from prometheus_client import Counter, Gauge, Histogram

from app.observability.metrics import REGISTRY

VOICE_SESSIONS = Counter(
    "voice_sessions_total", "Voice sessions by outcome", ["outcome"], registry=REGISTRY
)
VOICE_ACTIVE = Gauge("voice_active_sessions", "Active voice sessions", registry=REGISTRY)
VOICE_STT_LATENCY = Histogram(
    "voice_stt_duration_seconds",
    "STT finalize latency",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
    registry=REGISTRY,
)
VOICE_STT_ERRORS = Counter("voice_stt_errors_total", "STT failures", ["outcome"], registry=REGISTRY)
VOICE_TTS_LATENCY = Histogram(
    "voice_tts_duration_seconds",
    "TTS latency",
    ["outcome"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
    registry=REGISTRY,
)
VOICE_TTS_ERRORS = Counter("voice_tts_errors_total", "TTS failures", ["outcome"], registry=REGISTRY)
VOICE_TURN_LATENCY = Histogram(
    "voice_turn_duration_seconds",
    "End-to-end voice turn latency",
    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
    registry=REGISTRY,
)
VOICE_EVENTS = Counter("voice_events_total", "Voice lifecycle events", ["event"], registry=REGISTRY)
