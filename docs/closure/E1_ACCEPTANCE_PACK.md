# E1 — Speech provider acceptance pack (owner sign-off)

**Status: DRAFT — UNSIGNED, and E1 is currently OPEN (R13-B). The signature
block at the end is intentionally empty and must stay empty until the speech
image is reproducible.**
**Gate:** E1 (speech provider). An agent may prepare this pack; only the owner may
sign it, and only an outside party may make E1 `INDEPENDENTLY_SIGNED`.

> **R13-B caveat.** The CER and latency figures quoted in this pack come from a
> **hand-patched** Speaches container that no longer exists. On the unmodified
> pinned stack every Arabic TTS request fails (0 of 180 round-trips, N8). Do not
> sign E1 on those numbers; they cannot be reproduced today.

This pack collects, in one place, everything the owner needs to accept or reject
the speech provider for a Tier 1 (closed friendly pilot). It does not itself
close E1. Verdict on the platform remains **NO-GO** until every owner gate is
signed.

---

## 1. What is being accepted

| Layer | Artefact | Licence |
|---|---|---|
| STT server | Speaches, `ghcr.io/speaches-ai/speaches@sha256:1d4f852ff5b148d675bcd751f414835c0bcef2541c1df8ffdeb43714968aafe6` | MIT |
| STT model | `Systran/faster-whisper-small` | MIT |
| TTS voice | Piper `ar_JO-clartts-medium` | voice dataset CC-BY-4.0 |
| TTS engine | Piper fork `OHF-Voice/piper1-gpl` (shipped inside the Speaches image) | **GPL-3.0 — finding N6** |
| Runtime | CPU only, loopback `127.0.0.1:18001`, evaluation compose file | — |

The GPL-3.0 TTS engine is the open licence question (**N6**). Accepting E1 means
accepting that position, or recording a different decision.

---

## 2. Thresholds the owner is accepting (D6, assisted mode)

From `PLAN.md` §3 D6, now written into
`ops/voice-evidence/provider_eval/thresholds.yml`:

| Metric | Threshold |
|---|---|
| CER max, MSA | 0.15 |
| CER max, Egyptian | 0.30 |
| CER max, Gulf | 0.25 |
| Latency p50 | 6000 ms |
| Latency p95 | 12000 ms |
| RTF max | 0.50 |
| Error rate max | 0.01 |
| Concurrency points | 1, 2, 4, 8, 12 |
| Pilot concurrency | 2 |

**Not in this file and not measured:** the separate real-time gate (p95 ≤ 2000 ms
at n=8 on a measured GPU path). It is **NOT MEASURED** because the AMD ROCm path
is unverified on the RX 6700 XT (**N7**).

These are assisted-mode ceilings for a CPU pilot. They are not a claim that the
platform is real-time.

---

## 3. Measured evidence

### 3.1 R10-F (2026-12-05) — pinned stack, patched container

| Metric | Measured |
|---|---|
| CER mean (MSA / Egyptian / Gulf) | 0.0907 / 0.2094 / 0.1423 |
| p95 round-trip @ n=2 / n=8 / n=12 | 10.3 s / 41.2 s / 60.2 s |
| Peak RSS (Speaches container) | 1902 MiB |
| GPU | NOT MEASURED (N7) |

### 3.2 R12-E (2026-12-05) — cross-check, same pinned stack

| Metric | Measured |
|---|---|
| CER mean (MSA / Egyptian / Gulf) | 0.121 / 0.1907 / 0.1583 |
| p95 round-trip @ n=12 | 56.5 s |
| GPU | NOT MEASURED (N7 confirmed) |

R10-F and R12-E differ by roughly ±0.03 CER and ~4 s p95 at n=12. Both are
synthetic TTS→STT loops; the difference is run variance, not a quality change.

### 3.3 R12-I (2026-12-06) — clean re-run, **unpatched** pinned stack

Three consecutive harness runs on a freshly started pinned image, no manual
patching:

| Run | MSA | Egyptian | Gulf |
|---|---|---|---|
| 1 | 0 ok / 20 | 0 ok / 20 | 0 ok / 20 |
| 2 | 0 ok / 20 | 0 ok / 20 | 0 ok / 20 |
| 3 | 0 ok / 20 | 0 ok / 20 | 0 ok / 20 |

**0 of 180 round-trips succeeded. CER is undefined.**

Cause: Arabic TTS returns HTTP 500 on every request —

```
RuntimeError: Invalid fd was supplied: -1
  File "piper/voice.py", line 54, in phonemize
    text = tashkeel_run(text)
```

This is finding **N8** reproducing exactly: the Speaches image ships without the
tashkeel phonemizer model. R10-F and R12-E numbers were produced only after the
model file was copied into the container by hand (an eval-time fix, recorded in
N8). **The pinned compose file alone cannot reproduce the recorded CER.**

---

## 4. Known limitations the owner is accepting

| Finding | Meaning | State |
|---|---|---|
| **N6** | No permissive verified Arabic TTS path; maintained Piper fork is GPL-3.0 | OPEN |
| **N7** | AMD ROCm GPU path unverified on the RX 6700 XT; all latency is CPU-only | OPEN |
| **N8** | Pinned Speaches image cannot synthesise Arabic without a manual tashkeel model copy; unpatched error rate is 100% | OPEN |
| **N11** | Argon2 `t=6` measures 57.5 ms in R13-A and 68.2 ms in R13-V on the development host; pilot-host measurement remains outstanding | PASS on this host only; E3 remains OPEN |

Synthetic dialect audio is **not** real-world accuracy. Real customer audio was
never used.

### Owner question — N8 model download and N6 licence position

The N8 image fix requires the tashkeel model. The R13-A report identifies the
voice asset as 63 MB but does not state the exact size of
`libtashkeel_model.ort`; agent B must confirm that size before downloading it.
Agent B must stop and ask the owner before pulling any model or other artifact
larger than approximately 200 MB.

The N6 licence position is unchanged: the Piper TTS engine is GPL-3.0. The
owner must accept or decline that position in this pack. Neither the model
download nor this technical evidence changes the E1 state; E1 remains OPEN
until the image is reproducible and the owner signs.

---

## 5. What signing means

Signing E1 records that the owner:

1. accepts the pinned provider identity and the GPL-3.0 engine position (N6), or
   records a different licence decision;
2. accepts the D6 assisted-mode thresholds in §2;
3. understands that the recorded CER requires an in-container patch (N8) and
   that the unpatched image fails 100% of Arabic TTS requests;
4. understands that GPU and real-time behaviour are unmeasured (N7).

Signing E1 does **not** close E2, E3, E4, the independent security assessment,
G18/G19, or owner authorization. It does not change the **NO-GO** verdict.

---

## 6. Signature block (owner only — leave empty until signed)

| Field | Value |
|---|---|
| Decision | ☐ ACCEPT E1 as scoped above   ☐ DECLINE   ☐ ACCEPT WITH CONDITIONS |
| Conditions / licence decision | |
| Accepted thresholds reference | D6, `ops/voice-evidence/provider_eval/thresholds.yml` |
| Name | |
| Role / organisation | |
| Signature | |
| Date (UTC) | |
| Register entry reference | |

**This block must remain empty until a named human signs it. An agent must never
fill it in, and simulation never closes this gate.**
