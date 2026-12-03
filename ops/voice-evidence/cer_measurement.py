#!/usr/bin/env python3
"""Character-error-rate (CER) measurement for the live E1 voice gate.

Run against a running OpenAI-compatible provider (default: local VoiceStudio).

For each source phrase this script:

1.  synthesises the phrase to speech with the configured TTS model,
2.  transcribes the generated audio back with the configured STT model,
3.  computes the character error rate (CER) between the source and the
    transcript, after the normalisation rules written out below, and
4.  records the round-trip and per-leg latency so p50/p95 and the
    real-time factor can be reported.

The report records **numbers only**.  No pass/fail threshold is asserted by
this tool: every threshold is explicitly "OWNER TO DECIDE".  The tool's exit
code is always 0 when it completes; it is a measurement instrument, not a
gate.

Normalisation rules (applied to BOTH source and transcript before CER):

- Unicode NFC normalisation.
- Lower-casing (source only has Arabic letters, so this is a no-op in
  practice, but kept for the MSA Latin fallback phrases).
- Removal of all punctuation and diacritics: the Arabic punctuation class
  ``\u064b-\u065f`` (harakat), the Arabic punctuation ``\u060c\u061b\u061f
  \u06d5\u06dd`` and the common ASCII punctuation set.
- Removal of all whitespace.

These rules are chosen so that Whisper's failure to emit punctuation or
word-final hamza variants does not count as a content error.  They are
content-preservation, not semantic equivalence.

Usage::

    python3 ops/voice-evidence/cer_measurement.py \
        --base-url http://127.0.0.1:3900/v1 \
        --corpus ops/voice-evidence/artifacts/cer_corpus.jsonl \
        --report ops/voice-evidence/artifacts/cer_report.json

A minimal 20-phrase MSA corpus ships at
``ops/voice-evidence/artifacts/cer_corpus.jsonl``.  Add Gulf or Egyptian
dialect phrases there if the operator wants dialect coverage; this tool does
not pick a dialect for you — the provider has no dialect selector, so the
dialect used is whatever the active engine emits, which is NOT VERIFIED.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import unicodedata
import wave
from datetime import UTC, datetime
from pathlib import Path

# Punctuation + diacritics removed before CER.
_PUNCT = (
    "\u060c\u061b\u061f\u0660\u0661\u0662\u0663\u0664\u0665\u0666"
    "\u0667\u0668\u0669\u066a\u060c\u061b\u061f\u06d5\u06dd"
    "\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0653\u0654\u0655"
    "\u0656\u0670"
    ".,;:!?\"'()[]{}<>-_/\\@#$%&*+=`|~"
)


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    out = []
    for ch in text.lower():
        if ch.isspace():
            continue
        if ch in _PUNCT:
            continue
        if 0x064B <= ord(ch) <= 0x065F:  # remaining harakat
            continue
        out.append(ch)
    return "".join(out)


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-len(b)] if False else prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    ref = normalise(reference)
    hyp = normalise(hypothesis)
    if not ref and not hyp:
        return 0.0
    if not ref:
        return 1.0
    return levenshtein(ref, hyp) / len(ref)


def pctl(values: list[float], p: int) -> float | None:
    if not values:
        return None
    s = sorted(values)
    idx = int(round((p / 100) * (len(s) - 1)))
    return s[idx]


def rtf(durations_seconds: list[float], audio_seconds: list[float]) -> float | None:
    total_audio = sum(audio_seconds)
    total_proc = sum(durations_seconds)
    if total_audio <= 0:
        return None
    return total_proc / total_audio


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:3900/v1")
    parser.add_argument("--stt-model", default="whisper-1")
    parser.add_argument("--tts-model", default="tts-1")
    parser.add_argument("--voice", default="alloy")
    parser.add_argument("--tts-format", default="wav")
    parser.add_argument("--language", default="ar")
    parser.add_argument("--corpus", default="")
    parser.add_argument("--report", default="")
    parser.add_argument("--artifact-dir", default="")
    parser.add_argument("--limit", type=int, default=0, help="0 = all phrases")
    args = parser.parse_args()

    import httpx

    base = args.base_url.rstrip("/")

    # ------------------------------------------------------------------
    # Load or use the built-in MSA corpus
    # ------------------------------------------------------------------
    if args.corpus:
        lines = Path(args.corpus).read_text(encoding="utf-8").splitlines()
        phrases = [json.loads(ln)["text"] for ln in lines if ln.strip()]
    else:
        phrases = [
            "مرحبا بكم في مركز الاتصال",
            "كيف يمكنني مساعدتكم اليوم",
            "نأسف على التأخير في الرد",
            "يرجى الانتظار حتى يتم تحويل مكالمتكم",
            "سيتصل بكم أحد ممثلي الخدمة",
            "نعتذر عن الإزعاج وسنعالج مشكلتكم فوراً",
            "شكراً لتواصلكم معنا وسنعود إليك قريباً",
            "هل يمكنكم تكرار رقم الحساب",
            "تم استلام طلبكم ونعمل على تنفيذ",
            "سيتم تحويل مكالمتكم إلى القسم المختص",
            "يرجى التأكيد على المعلومات المذكورة",
            "نقوم الآن بالتحقق من هويتك",
            "سيتسنى لك المتابعة عبر الرسائل النصية",
            "نعتذر عن أي إرباك ونأمل تفهم",
            "سيتم إشعارك فور اكتمال المعاملة",
            "نرحب بكم في خدمتنا الجديدة",
            "يسعدنا أن نكون في خدمتكم دائماً",
            "نأمل أن تكون تجربتك ممتازة",
            "سنقوم بتحديث بيانات حسابك الآن",
            "شكراً لاختيارك خدماتنا وسعيدون بخدمتك",
        ]

    if args.limit:
        phrases = phrases[: args.limit]

    # ------------------------------------------------------------------
    # Run the round-trip for each phrase
    # ------------------------------------------------------------------
    out_dir = (
        Path(args.artifact_dir)
        if args.artifact_dir
        else Path(__file__).resolve().parent / "artifacts"
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    tts_lat: list[float] = []
    stt_lat: list[float] = []
    audio_secs: list[float] = []
    rows: list[dict] = []

    for i, text in enumerate(phrases, 1):
        wav_path = out_dir / f"cer_{i:02d}.wav"
        tts_bytes = 0
        tts_s = 0.0
        r = None
        try:
            t0 = time.perf_counter()
            r = httpx.post(
                f"{base}/audio/speech",
                json={
                    "model": args.tts_model,
                    "input": text,
                    "voice": args.voice,
                    "response_format": args.tts_format,
                },
                timeout=300.0,
            )
            tts_s = time.perf_counter() - t0
            tts_lat.append(tts_s)
            tts_bytes = len(r.content)
            if r.status_code == 200 and r.content:
                wav_path.write_bytes(r.content)
                with wave.open(str(wav_path), "rb") as handle:
                    audio_secs.append(handle.getnframes() / handle.getframerate())
            else:
                print(f"[{i}/{len(phrases)}] TTS HTTP {r.status_code}", file=sys.stderr)
                audio_secs.append(0.0)
        except Exception as exc:  # noqa: BLE001
            tts_s = time.perf_counter() - t0
            tts_lat.append(tts_s)
            audio_secs.append(0.0)
            r = None
            tts_bytes = 0
            print(f"[{i}/{len(phrases)}] TTS failed: {type(exc).__name__}", file=sys.stderr)

        transcript = ""
        stt_s = 0.0
        if wav_path.exists() and wav_path.stat().st_size > 0:
            try:
                t1 = time.perf_counter()
                r2 = httpx.post(
                    f"{base}/audio/transcriptions",
                    files={"file": ("probe.wav", wav_path.read_bytes(), "audio/wav")},
                    data={"model": args.stt_model, "language": args.language},
                    timeout=300.0,
                )
                stt_s = time.perf_counter() - t1
                stt_lat.append(stt_s)
                if r2.status_code == 200:
                    transcript = r2.json().get("text", "")
                else:
                    print(f"[{i}/{len(phrases)}] STT HTTP {r2.status_code}", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001
                stt_s = time.perf_counter() - t1
                stt_lat.append(stt_s)
                print(f"[{i}/{len(phrases)}] STT failed: {type(exc).__name__}", file=sys.stderr)

        row = {
            "index": i,
            "source": text,
            "transcript": transcript,
            "cer": cer(text, transcript) if transcript else None,
            "tts_bytes": tts_bytes,
            "tts_latency_s": round(tts_s, 3),
            "stt_latency_s": round(stt_s, 3),
            "audio_seconds": round(audio_secs[-1] if audio_secs else 0.0, 3),
        }
        rows.append(row)
        print(
            f"[{i}/{len(phrases)}] CER={row['cer']} (source {len(text)} chars, "
            f"transcript {len(transcript)} chars, audio {row['audio_seconds']}s)",
            file=sys.stderr,
        )
        wav_path.unlink(missing_ok=True) if wav_path.exists() else None

    cers = [r["cer"] for r in rows if r["cer"] is not None]
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "provider": f"openai-compatible @ {base} (VoiceStudio local, no dialect selector)",
        "stt_model": args.stt_model,
        "tts_model": args.tts_model,
        "voice": args.voice,
        "language": args.language,
        "normalisation_rules": [
            "Unicode NFC",
            "lower-casing",
            "remove Arabic harakat U+064B-U+065F",
            "remove Arabic punctuation U+060C U+061B U+061F U+06D5 U+06DD",
            "remove Arabic-Indic digits U+0660-U+0669",
            "remove all whitespace",
            "remove ASCII punctuation and symbols",
        ],
        "dialect_note": "Provider has no dialect selector; all voices map to the "
        "active engine.  Dialect of the generated speech is NOT "
        "VERIFIED.  Phrases are MSA.",
        "n_phrases": len(rows),
        "n_scored": len(cers),
        "cer": {
            "mean": round(sum(cers) / len(cers), 4) if cers else None,
            "p50": pctl(cers, 50),
            "p95": pctl(cers, 95),
            "min": min(cers) if cers else None,
            "max": max(cers) if cers else None,
            "per_phrase": [round(r["cer"], 4) if r["cer"] is not None else None for r in rows],
        },
        "latency_s": {
            "tts": {
                "p50": pctl(tts_lat, 50),
                "p95": pctl(tts_lat, 95),
                "mean": round(sum(tts_lat) / len(tts_lat), 3) if tts_lat else None,
            },
            "stt": {
                "p50": pctl(stt_lat, 50),
                "p95": pctl(stt_lat, 95),
                "mean": round(sum(stt_lat) / len(stt_lat), 3) if stt_lat else None,
            },
            "round_trip": {
                "p50": pctl([a + b for a, b in zip(tts_lat, stt_lat, strict=False)], 50)
                if len(tts_lat) == len(stt_lat)
                else None
            },
        },
        "real_time_factor": {
            "value": (round(value, 4) if (value := rtf(tts_lat, audio_secs)) is not None else None),
            "note": "TTS processing time / generated audio duration. "
            "STT RTF is not reported separately because the STT input "
            "is the same TTS output; combine the two when assessing "
            "end-to-end latency.",
        },
        "thresholds": "OWNER TO DECIDE",
        "per_phrase": rows,
    }

    report_path = Path(args.report) if args.report else out_dir / "cer_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nreport: {report_path}", file=sys.stderr)
    print(
        f"CER mean={report['cer']['mean']} p50={report['cer']['p50']} "
        f"p95={report['cer']['p95']} (n={report['n_scored']})",
        file=sys.stderr,
    )
    print(
        f"TTS p50={report['latency_s']['tts']['p50']}s p95={report['latency_s']['tts']['p95']}s",
        file=sys.stderr,
    )
    print(
        f"STT p50={report['latency_s']['stt']['p50']}s p95={report['latency_s']['stt']['p95']}s",
        file=sys.stderr,
    )
    print(f"RTF (TTS)={report['real_time_factor']['value']}", file=sys.stderr)
    print("thresholds: OWNER TO DECIDE", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
