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

---

## R10-D candidate plan (measurement only — NOTHING downloaded or installed)

**Status:** plan only. **No model was downloaded and nothing was installed.**
This section lists 3 self-hosted STT and 3 self-hosted TTS candidates, verified
from each project's own repository / model card / configuration docs on
**2026-12-05**. Every cell that could not be confirmed from those sources is
marked **UNKNOWN**. A blank or UNKNOWN is **not** support.

**Acceptance set (owner-provided):** MSA baseline plus Egyptian and Gulf, **20
synthetic phrases each**, equal weight for Egyptian and Gulf. **Pilot
concurrency target 8**; the harness tests **1, 2, 4, 8, 12**. Synthetic audio is
a smoke test, not a dialect-accuracy measure (see the consent protocol above).

### STT candidates

| Candidate | Arabic / dialect | OpenAI-compatible API | Hardware (RX 6700 XT) | Auth | Headless | Licence (commercial/server) | Model download |
|---|---|---|---|---|---|---|---|
| **Speaches** (faster-whisper) | Arabic via Whisper `large-v3`; dialects depend on the model — **verify per dialect** | **Yes** — OpenAI-compatible audio API, streaming via SSE | CPU or GPU; **ROCm UNKNOWN** (docs show CPU + CUDA images) | **Yes** — `api_key` env; when set, required for all API requests except `/health`, `/docs`, `/openapi.json`, UI | **Yes** — Docker/Compose | **MIT** | `Systran/faster-whisper-large-v3` `model.bin` = **2944.3 MiB** |
| **whisper.cpp server** | Whisper multilingual; the server page does **not** list languages — **model-level, verify** | **OAI-like**, but only `/inference` is documented; `/v1/audio/transcriptions` **UNKNOWN** | CPU yes; CUDA, Vulkan, **HIP/ROCm** (`-DGGML_HIP=1`, `-DAMDGPU_TARGETS`); RX 6700 XT is `gfx1030` — **verify** | **UNKNOWN** — no `--api-key` documented | **Yes** — `whisper-server` binary / Docker | **MIT** | `ggml-large-v3.bin` = **2951.7 MiB** |
| **Vosk** | **Yes** — README lists Arabic among 20+ languages; models published | **No** — own protocol; needs an adapter | CPU (scales from Raspberry Pi to clusters); standard models are CPU | **UNKNOWN** — no auth documented | **Yes** — library + server examples | **Apache-2.0** (COPYING header: "Apache License Version 2.0") | **UNKNOWN** — the model server did not return `Content-Length`; check the Vosk models page before download |

### TTS candidates

| Candidate | Arabic | OpenAI-compatible API | Hardware (RX 6700 XT) | Auth | Headless | Licence (commercial/server) | Model download |
|---|---|---|---|---|---|---|---|
| **Piper** (maintained fork) | **Yes** — 3 `ar_JO` voices in the catalogue | **No** — CLI/own server; needs an adapter (Speaches can front it) | CPU-friendly; GPU **UNKNOWN** | **UNKNOWN** | **Yes** — CLI | Code split: archived `rhasspy/piper` is **MIT**; the maintained `OHF-Voice/piper1-gpl` is **GPL-3.0** (sidebar label "GPL-3.0 license"; exact clause in `COPYING`, **not fetched**). Voice models: `ar_JO-clartts-medium` dataset **CC-BY-4.0**; `ar_JO-kareem-low/medium` dataset license **"See URL" → NOT FOUND, owner must check** | ~**60.3 MiB** per Arabic voice (`.onnx`) |
| **Coqui XTTS-v2** | **Yes** — Arabic (`ar`) among 17 languages | **No** — Python library | GPU recommended; CPU slow | n/a | Library | **CPML** — model card: "This model is licensed under Coqui Public Model License." **Non-commercial**; separate commercial licence required (Coqui ceased operation — current path **NOT FOUND, owner must check**) | `model.pth` = **1781.4 MiB** |
| **Meta MMS-TTS (Arabic)** | **Yes** — `facebook/mms-tts-ara` | **No** — Transformers library | CPU/GPU (VITS) | n/a | Library | **CC-BY-NC 4.0** — model card: "The model is licensed as CC-BY-NC 4.0." **Non-commercial** | `model.safetensors` = **138.5 MiB** |

Sizes above were obtained from `Content-Length` HEAD responses or the Piper
`voices.json` (metadata only; **no model bytes were downloaded**).

### What this means for the choice

- **STT:** **Speaches** has the lowest integration cost — MIT, a documented
  OpenAI-compatible API, API-key auth, and the app's `openai` adapter already
  targets that API. Its AMD/ROCm path is **UNKNOWN**, so plan to measure CPU
  first, then CUDA/ROCm only if available. `whisper.cpp` is the fallback if a
  native binary is preferred; Vosk is the CPU-only, adapter-required fallback.
- **TTS:** **there is no verified permissive Arabic TTS path yet.**
  - **Piper**: the *voice* `ar_JO-clartts-medium` is CC-BY-4.0, but the
    *maintained engine* is GPL-3.0 — owner/legal must accept the copyleft terms
    (or pin the archived MIT engine, which is unmaintained). The `kareem` voices
    have no confirmed licence.
  - **XTTS-v2** (CPML) and **MMS-TTS** (CC-BY-NC 4.0) are **non-commercial**;
    using them in a commercial pilot needs a licence (XTTS) or is disallowed
    (MMS).
  - A practical route is **Speaches for TTS** (MIT server) over a permissively
    licensed Piper voice, but the voice licence and the Piper-engine licence must
    both be cleared first.

### STOP — awaiting the owner's candidate choice

Per the R10-D instruction, **nothing is downloaded or installed** until the owner
names the STT and TTS candidate (and accepts the licence). The harness
(`ops/voice-evidence/provider_eval/harness.py`) is ready to run against the chosen
OpenAI-compatible endpoint. **E1 remains NOT PASSED; no provider is accepted.**

## R10-D technical evaluation — licence record (2026-12-05)

**Status: licence facts recorded from the candidates' own repositories /
model cards / release metadata during the R10-D technical evaluation run. This is
a record of evidence, NOT an acceptance. E1 remains NOT PASSED.**

The owner-approved candidate set (R10-D) for the technical evaluation was:
**STT = Speaches (MIT) with `Systran/faster-whisper-small`; TTS = Piper
`ar_JO-clartts-medium` served through Speaches.**

### Licence record — evaluated stack (2026-12-05)

- **Speaches server (STT + TTS front-end): MIT.** Confirmed from the
  `speaches-ai/speaches` repository (`LICENSE`) during the candidate plan phase
  and re-verified during the evaluation run. Commercial/server use permitted
  subject to the MIT notice conditions.
- **`Systran/faster-whisper-small` (STT model): MIT.** Model + code licence from
  the `Systran/faster-whisper` repository (`LICENSE`).
- **Piper engine — maintained fork `OHF-Voice/piper1-gpl`: GPL-3.0.**
  Confirmed from the fork's repository metadata (sidebar label "GPL-3.0
  license"; licence text in the repository `COPYING` file was **not fetched** in
  this session, so the exact clause wording is **NOT FOUND here — owner/legal must
  check**). Archived upstream `rhasspy/piper` is **MIT** but unmaintained.
- **GPL-3.0 — separate-service use requires legal confirmation.** The evaluated
  architecture runs the GPL-3.0 Piper engine inside the MIT-licensed Speaches
  server as a separate service. The server is MIT, but the engine copyleft
  applies to the combined serving arrangement; owner/legal must accept the
  copyleft terms for this deployment shape or pin the archived MIT engine (with
  the owner's acknowledgement that it is unmaintained).
- **Piper voice `ar_JO-clartts-medium: CC-BY-4.0 (Attribution 4.0).**
  Dataset licence confirmed via the `rhasspy/piper-voices` release metadata
  (`voices.json`) during the evaluation run. Voice: Classical Arabic audiobook,
  Jordanian single male speaker; finetuned from an CC0 base plus MRD/SDP data.

### CC-BY-4.0 attribution text to display (for the `ar_JO-clartts-medium` voice)

> This voice evaluation uses the `ar_JO-clartts-medium` text-to-speech voice
> (Classical Arabic audiobook, single male speaker, Jordanian Arabic).
> Voice data: CC BY 4.0. Source: https://www.clartts.com/ . Engine:
> Piper (OHF-Voice/piper1-gpl, GPL-3.0) / Speaches (MIT).

Attribution fields that were **not fully confirmed** from primary sources in this
session (owner/legal to verify): the dataset author/creator name and any
third-party contributions. The licence type (CC-BY-4.0) itself is confirmed.

### Licence implications for the owner decision

- If the owner accepts the GPL-3.0 separate-service terms (or replaces the
  engine), the Speaches + clartts stack is licence-clear for evaluation.
- If the owner does not accept the GPL-3.0 terms, the TTS candidate changes
  (e.g., VoiceStudio AGPL or a commercially-licensed alternative) — the
  evaluation cannot proceed on the GPL-3.0 engine without legal sign-off.
