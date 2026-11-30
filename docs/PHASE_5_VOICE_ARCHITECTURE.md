# Phase 5 — Real-Time Bilingual Voice Architecture

## 0. Baseline
This is a native extension of the Phase 4 multi-agent platform. Voice does not
implement its own CRM, RAG, approval or orchestration logic. It is an input/output
modality in front of the existing Supervisor and specialists.

## 1. Audio transport
Authenticated WebSocket (`/api/v1/voice/sessions/{session_id}/audio`) using the
existing JWT access token supplied in the handshake `Authorization` header (never
in payload messages). Origin validation through existing CORS policy. Bounded
per-message size and per-session audio duration; bounded in-memory buffers; idle
and absolute timeouts. Structured JSON error frames only.

## 2. Voice session lifecycle
`VoiceSession` persisted in PostgreSQL with tenant, conversation, Principal,
language, provider identifiers and lifecycle state:
CREATED → CONNECTED → LISTENING → TRANSCRIBING → PROCESSING → RESPONDING →
COMPLETED, with INTERRUPTED / PAUSED / FAILED / CANCELLED branches. Illegal
transitions are rejected; session identity and tenant never come from audio data.

## 3. Provider abstraction (`app/voice/providers.py`)
Provider-neutral protocols:
- `SpeechToTextProvider`: `stream()`, partial/final `TranscriptionEvent`, health,
  error classification, timeout, cancellation.
- `TextToSpeechProvider`: `synthesize()` streaming `AudioChunk`, health, cancel.
- `VoiceActivityDetector`: local energy-based VAD (no vendor logic).
Concrete adapters are selected by validated configuration. No credentials are
hardcoded. The default adapters are **disabled/fail-closed**; a real provider must
be configured by an operator. No unrestricted fallback between providers, because
that could change data residency/retention.

## 4. STT and turn detection
Audio frames feed VAD and STT. Partial transcripts are surfaced as events and are
**never** authorization inputs. A final transcript is emitted only after end-of-turn
(silence threshold, max utterance duration, no-speech timeout). Barge-in detected
during assistant playback emits an interrupt event with a new turn/generation id.

## 5. Agent integration
On a finalized turn: run the transcript through the existing prompt-injection
scanner, then `run_multi_agent()` with the trusted `Principal`/tenant context.
Supervisor and specialists, arbitration, approval/outbox and citations are reused
unchanged. Conversation history, tenant, language and tool references are preserved.

## 6. TTS and barge-in
Only the validated final response text is synthesized. Each response carries a
`generation_id`; audio chunks are tagged with it. On interruption the previous
generation is cancelled, stale chunks are dropped, and a new turn is processed.
Completed tool operations are not falsely reported cancelled; no duplicate WRITE.

## 7. Security and privacy
JWT auth → trusted Principal → HMAC tenant context → conversation ownership check
before audio is accepted. RLS, tool governance, approval enforcement and output
guard remain in force. Raw audio is **not persisted by default**; transcripts are
stored only as ordinary conversation messages under the existing retention policy.
No raw audio, credentials or sensitive transcript content in logs/metrics. Provider
adapters expose data-handling metadata (region/retention) for operator review.

## 8. Observability
Low-cardinality Prometheus counters/histograms for sessions, STT latency, language
distribution (bounded ar/en/mixed), TTS latency/time-to-first-audio, agent latency,
barge-in and interruption counts. Importable Grafana dashboard provided.

## 9. Deployment requirements
Operator must provision STT/TTS provider configuration, credentials, audio privacy
policy and origin/CORS settings. No production deployment occurs in this phase.
