"""Synthetic bilingual voice evaluation manifest generator (P5.11).

No real audio is generated or shipped. Each case references a human-reviewed
reference transcript and expected intent; real STT/WER evaluation requires an
operator-supplied audio corpus and provider.
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).with_name("bilingual_audio_manifest.jsonl")

CASES = [
    ("ar-msa-refund", "ar", "ما هي سياسة الاسترجاع؟", "knowledge", "refund", False),
    ("ar-dialect-bill", "ar", "كم قيمة الفاتورة هذا الشهر؟", "crm_inquiry", "billing", False),
    ("ar-names", "ar", "اسمي أحمد العتيبي", "general_support", "names", False),
    ("ar-numbers", "ar", "الرقم ١٢٣٤ وخمسة آلاف", "general_support", "numbers", False),
    ("ar-date-currency", "ar", "التاريخ ١٥ يناير والسعر ٢٠٠ ريال", "general_support", "currency", False),
    ("ar-noisy", "ar", "مشكلة في الجهاز، لا يعمل", "general_support", "technical", True),
    ("ar-short", "ar", "مساعدة", "general_support", "short", False),
    ("ar-long", "ar", "لدي شكوى من قبل أسبوع ولم أحل المشكلة بعد وأريد تصعيدها", "complaint", "complaint", False),
    ("en-refund", "en", "What is the refund policy?", "knowledge", "refund", False),
    ("en-billing", "en", "How much is my bill this month?", "crm_inquiry", "billing", False),
    ("en-names", "en", "My name is John Smith", "general_support", "names", False),
    ("en-numbers", "en", "Account 12345 and five thousand", "general_support", "numbers", False),
    ("en-noisy", "en", "device isn't working, please help", "general_support", "technical", True),
    ("en-escalation", "en", "I want to escalate a complaint", "complaint", "complaint", False),
    ("mixed-code-switch", "mixed", "معلومات حسابي و refund policy", "combined", "multi_intent", False),
    ("mixed-terminology", "mixed", "my case status وسياسة الشحن", "combined", "multi_intent", False),
]


def main() -> None:
    rows = [
        {
            "id": cid, "language": lang, "reference_transcript": text,
            "expected_intent": intent, "category": category,
            "audio_source": "synthetic_no_audio", "noisy": noisy,
            "provider": "none", "provider_calls": 0,
            "wer_reference_available": False,
            "note": "Reference transcript only; real audio/WER requires operator corpus.",
        }
        for cid, lang, text, intent, category, noisy in CASES
    ]
    OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    print(f"wrote {len(rows)} cases")


if __name__ == "__main__":
    main()
