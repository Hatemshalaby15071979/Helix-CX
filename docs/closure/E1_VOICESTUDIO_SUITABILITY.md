# E1 — VoiceStudio Production-Suitability Assessment (on-premises)

**Status: TECHNICAL ASSESSMENT ONLY — E1 NOT PASSED.**
**Gate owner:** Provider / infrastructure owner.
**Assessment date:** 2026-12-04.
**Method:** read-only inspection of the installed application (process list, port
bindings, its own `README.md`, `LICENSE`, and non-credential configuration files).
VoiceStudio was **not started, stopped, or reconfigured**. No credential file was
read. No request was sent to the provider.

**Plain statement:** VoiceStudio is a **desktop application** (Electron GUI) that
also ships a documented Docker/server mode. It is **not** a production speech
service as installed here. Any production use requires an explicit owner
decision and the E1 sign-off; this document does not close E1.

**Installation observed:** `/home/hatem/.local/bin/VoiceStudio` (stripped ELF
launcher), `~/.config/VoiceStudio/` (Electron profile), runtime under
`~/.config/VoiceStudio/runtime/project` (Python 3.11 venv; `omnivoice`,
`faster_whisper`, `torch 2.10.0+rocm7.1`). Installed version: **0.5.8**
(`backend.json`). **Not running:** `pgrep -ix VoiceStudio` returned nothing and
no process listened on port 3900.

---

## (a) Listen address — loopback vs network

**Observed (config):** `~/.config/VoiceStudio/backend.json` contains
`"url": "http://127.0.0.1:3900"`, `"remote": false`, `"headless": false`,
`"window": true`. The last recorded backend bound to loopback.

**Observed (live):** no listener on 3900; the process is not running.

**Documented:** the README's Docker command publishes the service as
`-p 127.0.0.1:3900:3900`, i.e. loopback by default. The shipped README does not
document an in-application bind-address setting (the `docs/` tree referenced by
the README is not included in the installed runtime).

**Can it be changed through documented settings?** The container publish address
is operator-controlled (`-p <addr>:3900:3900`). An in-app listen-address setting
was **not found** in the shipped documentation.

**Verdict:** loopback default — **MEETS**. Documented in-app rebinding — **UNKNOWN**.

---

## (b) Authentication support and `VOICE_PROVIDER_API_KEY`

**Documented:** the Docker/server instructions set `OMNIVOICE_API_KEY` and state
"Open http://localhost:3900 and use the API key printed below." This documents a
server authentication mechanism for the container mode.

**Relevance to Helix-CX:** the `openai`-family voice adapter sends
`VOICE_PROVIDER_API_KEY` as a bearer token to `/v1/audio/speech` and
`/v1/audio/transcriptions`. Whether VoiceStudio's OpenAI-compatible endpoints
**enforce** that key was not verified live (the provider was not running).

**Verdict:** authentication support documented — **MEETS (documented)**.
`VOICE_PROVIDER_API_KEY` enforcement — **UNKNOWN (not live-verified)**.

---

## (c) Headless / service operation

**Observed:** the installed native launcher is an Electron application; the last
recorded session was `headless: false`, `window: true`. There is **no systemd
unit** (`systemctl --user list-unit-files` and `/etc/systemd/system` contain no
VoiceStudio/TTS unit) and no auto-restart supervision installed.

**Documented:** the README documents a **Docker** server image
(`ghcr.io/debpalash/voicestudio:stable`), which can run without a logged-in GUI
session.

**Verdict:** native binary as a headless service — **DOES NOT MEET**. Headless
via the documented container — **MEETS (documented, not run here)**. Auto-restart
/ supervision — **DOES NOT MEET** (operator must add a unit or orchestrator).

---

## (d) Concurrency

**NOT MEASURED.** VoiceStudio was not running, and the instruction was not to
start it. No documented concurrency limit was found in the shipped README.

**Verdict:** **UNKNOWN.**

---

## (e) Resource use (CPU / RAM / GPU)

**NOT MEASURED.** No synthesis was performed. Context only: the installer
downloaded a ~5.7 GB `torch 2.10.0+rocm7.1` runtime, and the launch script sets
`HSA_OVERRIDE_GFX_VERSION=10.3.0` for an AMD RX 6700 XT (`gfx1031`). No runtime
CPU/RAM/GPU figures were captured.

**Verdict:** **UNKNOWN.**

---

## (f) License terms for server or multi-user use

**License file:** `~/.config/VoiceStudio/runtime/project/LICENSE` —
**GNU Affero General Public License v3.0 (AGPL-3.0)**. The README badge and text
also state AGPL-3.0.

**Relevant clause (AGPL-3.0, preamble):**

> "It requires the operator of a network server to provide the source code of the
> modified version running there to the users of that server. Therefore, public
> use of a modified version, on a publicly accessible server, gives the public
> access to the source code of the modified version."

The README also states: "The AGPL-3.0 app stays free, including commercial use
under its terms." A separate commercial "VoiceStudio Pro" licence is offered for
paid client work across multiple machines.

**Verdict:** server/multi-user use is **permitted under AGPL-3.0**, subject to
its source-offer/copyleft obligations. **MEETS WITH OBLIGATIONS** — legal owner
must accept the AGPL terms (and decide whether a commercial licence is needed).

---

## (g) Outbound connections and cloud/analytics settings

**Observed (config):** `~/.config/VoiceStudio/cloud-switches.json` =
`{"accountEnabled":true,"syncEnabled":false,"prompted":true}`. The account switch
is **enabled**; sync is disabled.

**Observed (install log):** the runtime installer downloaded from
`download.pytorch.org` (~5.7 GB), i.e. outbound traffic during installation is
expected and documented.

**Documented:** the README states "Everything above is free, runs on your own
hardware and needs no account. Pro and Cloud are optional." The Docker image is
pulled from GHCR/Docker Hub. No documented in-app analytics/telemetry toggle was
found in the shipped README (the README's Supermetry badge is a web view counter,
not application telemetry).

**Verdict:** install-time outbound — **MEETS (documented)**. Runtime telemetry
and the effect of `accountEnabled: true` — **UNKNOWN**; the owner must confirm
there is no unsolicited egress before production.

---

## (h) The earlier zero-byte TTS stall

**Documented cause:** none. The repository records phrase 2 of the CER run as
TTS HTTP 200 with **0 audio bytes**, classified as a **provider-success /
empty-body stall**, not a content error. It could not be reproduced while the
provider was stopped (`ConnectError`), so the root cause is **not documented**.

**Mitigation (code):** `OpenAITTSProvider` now buffers the response, rejects an
empty body, validates `Content-Length` when present, and validates the WAV
RIFF/WAVE length; `TTSService` rejects empty output and opens the circuit
breaker; the WebSocket sends a text fallback instead of playing empty audio.

**Verdict:** root cause — **DOES NOT MEET (unknown)**. Failure handling —
**MEETS (mitigation present and tested)**.

---

## Requirement → evidence → verdict

| Requirement | Evidence | Verdict |
|---|---|---|
| Loopback-only default bind | `backend.json` `127.0.0.1:3900`; README `-p 127.0.0.1:3900:3900` | **MEETS** |
| Bind address changeable through documented settings | container publish is operator-controlled; no in-app setting found | **UNKNOWN** |
| Authentication supported | README `OMNIVOICE_API_KEY` for server mode | **MEETS (documented)** |
| `VOICE_PROVIDER_API_KEY` enforced | adapter sends bearer; live enforcement not verified | **UNKNOWN** |
| Headless operation (native) | Electron GUI, `headless:false`, no unit | **DOES NOT MEET** |
| Headless operation (container) | README Docker server | **MEETS (documented, not run)** |
| Auto-restart / service supervision | no systemd unit installed | **DOES NOT MEET** |
| Documented concurrency limit | not found in shipped README | **UNKNOWN** |
| Measured concurrency (1/2/4) | not run (provider stopped) | **NOT MEASURED** |
| Measured CPU/RAM/GPU | not run | **NOT MEASURED** |
| Licence permits server/multi-user use | AGPL-3.0 §13 source-offer obligation | **MEETS WITH OBLIGATIONS** |
| No unsolicited outbound/telemetry | `accountEnabled:true`, `syncEnabled:false`; no documented toggle | **UNKNOWN** |
| Zero-byte TTS failure handled | adapter rejects empty/truncated audio | **MEETS (mitigation)** |
| Zero-byte TTS root cause documented | none recorded | **DOES NOT MEET (unknown)** |

---

## Conclusion

VoiceStudio is a **desktop application** with an optional documented container
server mode. It is not evidenced as a production speech service: headless
supervision, concurrency, resource use and runtime egress are unproven, and its
AGPL-3.0 obligations apply. **E1 remains NOT PASSED.** Production use requires an
owner decision, a live-provider acceptance run against the chosen provider, and
the signed approval register entry.
