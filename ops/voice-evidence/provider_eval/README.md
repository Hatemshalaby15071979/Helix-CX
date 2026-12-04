# Provider evaluation kit (evaluation only, not production)

A provider-neutral harness for any **OpenAI-compatible** STT/TTS endpoint. It
measures the things E1 needs evidence for — health/auth, TTS→STT round-trip CER,
latency p50/p95, real-time factor, concurrency, failure handling and resource
use — and writes JSON plus a markdown summary.

Nothing here is deployed. `docker-compose.speech-eval.yml` (repo root) is a
test-only file and is **not started by this kit**.

## What it does NOT prove

- **Synthetic dialect audio is not real-world accuracy.** The Egyptian and Gulf
  phrases are text that a TTS engine renders; CER on synthetic audio says
  nothing about real callers, accents, noise or code-switching. A consent-based
  real-recording protocol is prepared separately and must be run later.
- **GPU is not claimed unless measured.** If `rocm-smi`/`nvidia-smi` gives no
  reading, the report says `NOT MEASURED`. Never read a CPU-only run as GPU
  support.
- It does not replace the independent security assessment or the E1 owner
  sign-off.

## Requirements

- The backend venv (so `app.services.arabic` is importable for CER).
- `httpx` and `pyyaml` (already in the backend environment).
- A provider endpoint, or `--mock` for a plumbing self-test.

## Commands

```bash
cd backend

# Plumbing self-test against the bundled stdlib mock (no provider needed):
.venv/bin/python ../ops/voice-evidence/provider_eval/harness.py --mock all

# Real provider (any OpenAI-compatible endpoint):
.venv/bin/python ../ops/voice-evidence/provider_eval/harness.py \
  --tts-url https://tts.example.internal --stt-url https://stt.example.internal \
  --tts-model <tts-model> --stt-model <stt-model> --voice <voice> \
  --api-key "$VOICE_PROVIDER_API_KEY" \
  --provider-pid <pid-of-provider-process> \
  all
```

`--api-key` is read at run time and never written to the result files.

## Subcommands

| Command | Measures |
|---|---|
| `health` | `GET /models` on TTS and STT; HTTP status and auth result. |
| `roundtrip` | TTS each phrase, STT the audio, normalised CER per dialect. |
| `concurrency` | N simultaneous round-trips at each target in `thresholds.yml`. |
| `resources` | CPU/RAM/GPU sampled during a concurrency run. |
| `failures` | Real adapters driven through empty/truncated/badwav/500. |
| `all` | All of the above. |

## Thresholds — OWNER TO DECIDE

`thresholds.yml` ships with every value `null`. While null, the verdict is
`OWNER TO DECIDE`; the harness never invents pass/fail. Fill a value only after
deciding the target, then re-run.

## Files

| File | Purpose |
|---|---|
| `harness.py` | Main runner and report writer. |
| `phrases_ar.json` | 20 MSA + 20 Egyptian + 20 Gulf synthetic phrases. |
| `thresholds.yml` | Owner-decided pass/fail thresholds. |
| `resource_sampler.py` | `/proc` + `rocm-smi`/`nvidia-smi` sampling. |
| `mock_provider.py` | Stdlib OpenAI-compatible mock (ok/empty/truncated/badwav/500/slow). |
| `failure_injection.py` | Drives the app's real adapters against the mock. |
| `results/` | Generated JSON + markdown (git-ignored). |

## Hardware note

The owner host (MSI MS-7D08, i7-10700, 16 GiB RAM, RX 6700 XT 12 GB shared with
the desktop, Ubuntu 26.04.1) is a **development and pilot machine, not a
production server**. Record peak RAM for stack-only, model-only and both, and
report the consequence if ROCm is unsupported.
