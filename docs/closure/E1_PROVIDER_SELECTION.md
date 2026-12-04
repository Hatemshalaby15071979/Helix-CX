# E1 — self-hosted speech provider selection framework

**Status: framework only. E1 NOT PASSED. No provider has been accepted.**
This document does not install, download or run any model. It records what was
verified from each candidate's own repository/documentation on 2026-12-04, and
marks everything else **UNKNOWN**.

> The owner host (MSI MS-7D08, i7-10700, 16 GiB RAM, RX 6700 XT 12 GB shared with
> the desktop, Ubuntu 26.04.1) is a **development and pilot machine, not a
> production server**. Numbers measured on it are pilot numbers. Production
> hardware must provide a dedicated GPU (no desktop sharing), redundancy and
> monitoring.

## How to use this

1. Fill `thresholds.yml` (OWNER TO DECIDE) — CER per dialect, p95 latency, RTF,
   error rate.
2. Pick a candidate whose licence you accept.
3. Run `ops/voice-evidence/provider_eval/harness.py` against it (CPU and GPU).
4. Attach the JSON + markdown summary to the E1 sign-off.

The harness requires an **OpenAI-compatible** endpoint. Candidates that do not
ship one need a thin adapter; that adapter cost is noted.

## STT candidates

| Candidate | Arabic | OpenAI-compatible API | Hardware | Auth | Headless/service | Licence (server/commercial) |
|---|---|---|---|---|---|---|
| **Speaches** (faster-whisper) | Whisper supports Arabic — **verify the chosen model** | **Yes** (OpenAI audio API; streaming via SSE) | CPU or GPU (CUDA image); CPU viable | API-key auth (documented) | Docker/Compose; runs headless | **MIT** — commercial use permitted |
| **whisper.cpp server** | Whisper supports Arabic | **Yes** (`/v1/audio/transcriptions`) | CPU strong; CUDA/Vulkan/Metal builds | **UNKNOWN** (server has no built-in auth by default) | Native server binary; headless | **MIT** |
| **faster-whisper** (library) | Whisper supports Arabic | No — needs Speaches or a wrapper | CPU/GPU (CTranslate2) | n/a | Library | **MIT** |
| **Vosk** | Arabic models published | No — needs an adapter | CPU; small models | n/a | Library/server examples | **Apache-2.0** |
| **NVIDIA NeMo** | Arabic ASR models | No — needs an adapter | GPU strongly preferred | n/a | Library | **Apache-2.0** (model licences vary) |

## TTS candidates

| Candidate | Arabic | OpenAI-compatible API | Hardware | Auth | Headless/service | Licence (server/commercial) |
|---|---|---|---|---|---|---|
| **VoiceStudio / OmniVoice** | Arabic voices — **verify installed voice** | **Yes** (documented server mode) | AMD ROCm observed (torch 2.10+rocm7.1); GPU preferred | `OMNIVOICE_API_KEY` documented | Electron GUI; container server mode documented (see E1 suitability) | **AGPL-3.0** — network-source obligation; commercial "Pro" licence exists |
| **Coqui XTTS-v2** | **Yes** — Arabic (`ar`) among 17 languages (model card) | No — needs an adapter | GPU recommended; CPU slow | n/a | Library | **CPML** — **non-commercial**; separate commercial licence required (Coqui shut down — owner must verify current terms) |
| **Piper** | Arabic voices exist in the voice catalogue — **verify per-voice licence** | No — needs an adapter | CPU-friendly | n/a | CLI/server examples | Code **MIT**; **per-voice model licences vary** (some non-commercial) — check each MODEL_CARD |
| **Kokoro** | Arabic support **UNKNOWN** | No (via Speaches only) | CPU/GPU | n/a | Library | **Apache-2.0** |
| **Meta MMS-TTS** | Arabic (`ara`) | No — needs an adapter | CPU/GPU | n/a | Library | **CC-BY-NC 4.0** — **non-commercial**; not suitable for a commercial pilot |

Cells marked **UNKNOWN** were not confirmed from the candidate's own docs at the
time of writing. Do not treat a blank or UNKNOWN as support.

## Licence notes (quoted/paraphrased from the projects)

- **MIT / Apache-2.0** (Speaches, whisper.cpp, faster-whisper, Vosk, NeMo, Piper
  code, Kokoro): permissive; commercial use allowed subject to the usual
  notice/attribution conditions.
- **AGPL-3.0** (VoiceStudio): "It requires the operator of a network server to
  provide the source code of the modified version running there to the users of
  that server." If Helix-CX serves VoiceStudio to users over a network and
  modifies it, the AGPL source-offer obligation applies. Owner/legal must accept
  this or buy the commercial licence.
- **CPML** (Coqui XTTS-v2): the model card states the model is under the Coqui
  Public Model License; that licence restricts commercial use and requires a
  separate commercial licence. Coqui ceased operation in 2024, so the current
  commercial-licence path is **NOT FOUND — owner must check**.
- **CC-BY-NC 4.0** (Meta MMS): non-commercial only; **DOES NOT MEET** a
  commercial deployment.

## Recommended shortlist (for the owner to confirm)

- **STT:** Speaches (MIT, OpenAI-compatible, Arabic via Whisper) — lowest
  integration cost because the app's `openai` adapter already targets the same
  API.
- **TTS:** decide between VoiceStudio (already installed, AGPL) and a
  commercially-licensed alternative. XTTS-v2 and MMS are non-commercial unless a
  licence is obtained. Do not assume a permissive TTS path exists.

This is a recommendation to test, not an acceptance.

## Consent-based real-recording protocol (prepared, NOT collected)

Synthetic dialect audio is **not** a measure of real accuracy. Before relying on
dialect CER:

1. Written, informed consent per speaker; state purpose, storage, retention and
   deletion date.
2. Read the same 20 phrases per dialect in a quiet room, 16 kHz mono, two
   microphones if possible.
3. Store recordings encrypted, access-limited, with a deletion schedule; do not
   commit audio to the repo.
4. Score with the same normalisation as the harness; report per-speaker and
   aggregate.
5. Delete on the agreed date and record the deletion.

## Hardware / inputs

Supplied by the owner: MSI MS-7D08, i7-10700 (8c/16t), 16 GiB RAM, RX 6700 XT
12 GB (shared with desktop), Ubuntu 26.04.1, kernel 7.0.0-44, GNOME 50/Wayland.
Pilot concurrency target: **8**.

Still required before a real E1 run:

| Input | Why |
|---|---|
| Expected simultaneous calls (confirm 8) | Sizes the concurrency test and capacity. |
| Dialect(s) to prioritise (MSA + Egyptian + Gulf?) | Chooses the CER set. |
| Audio retention policy | Drives `VOICE_STORE_AUDIO` and the provider's own retention. |
| Network placement (same host / VLAN / air-gapped) | Drives firewall and egress rules. |
| GPU path decision | ROCm/Vulkan support for this exact GPU must be measured; if unsupported, CPU-only numbers and their consequence. |
| Model download budget | Every model download size must be approved before download. |
| Chosen candidate + accepted licence | Blocks any acceptance. |

**E1 remains NOT PASSED. No provider is accepted by this document.**
