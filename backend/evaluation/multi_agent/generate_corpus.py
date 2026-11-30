"""Reproducible bilingual evaluation corpus generator (P4.5.2).

All cases are synthetic contact-center scenarios. No production data is used.
Run: python -m evaluation.multi_agent.generate_corpus
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).with_name("bilingual_corpus_v2.jsonl")

# (category, ar templates, en templates, intent, agents, deps, escalation, approval)
TEMPLATES = [
    ("billing", ["كم قيمة فاتورتي هذا الشهر؟", "ما هي تفاصيل فاتورة الشحن؟"],
     ["How much is my bill this month?", "Show my invoice details"], "crm_inquiry", ["crm"], [], False, False),
    ("payment", ["كيف أدفع الفاتورة؟", "مشكلة في الدفع بالبطاقة"],
     ["How do I pay my invoice?", "Card payment failed"], "crm_inquiry", ["crm"], [], False, False),
    ("account", ["معلومات حسابي وطلباتي", "بيانات الحساب من فضلك"],
     ["Please show my account information", "My account details"], "crm_inquiry", ["crm"], [], False, False),
    ("case_history", ["حالتي الأخيرة والتفاصيل", "أريد معرفة حالة طلبي"],
     ["Show my last support case", "What happened with my case?"], "crm_inquiry", ["crm"], [], False, False),
    ("technical", ["كيف أصلح مشكلة في جهازي؟", "الجهاز لا يعمل"],
     ["How do I troubleshoot my device?", "My device is not working"], "general_support", ["customer_support"], [], False, False),
    ("complaint", ["لدي شكوى وأريد تصعيدها", "أريد التحدث مع مشرف"],
     ["I want to escalate a complaint", "Let me speak to a human agent"], "complaint", ["escalation"], [], True, False),
    ("refund", ["ما هي سياسة الاسترجاع؟", "مدة الاسترجاع والضمان"],
     ["What is the refund policy?", "Tell me about warranty and refunds"], "knowledge", ["knowledge", "customer_support"], ["knowledge"], False, False),
    ("service_availability", ["ما هي أوقات الخدمة؟", "هل الخدمة متاحة الآن؟"],
     ["What are the service hours?", "Is the service available now?"], "knowledge", ["knowledge", "customer_support"], ["knowledge"], False, False),
    ("escalation", ["أريد تصعيد طلبي", "مشكلة لم تحل أريد مساعدة"],
     ["Please escalate my issue", "Unresolved issue, I need help"], "complaint", ["escalation"], [], True, False),
    ("multi_intent", ["معلومات حسابي وسياسة الاسترجاع", "فاتورتي وسياسة الشحن"],
     ["my account and shipping policy", "my invoice and refund policy"], "combined", ["crm", "knowledge", "customer_support"], ["knowledge"], False, False),
]


def build() -> list[dict]:
    cases: list[dict] = []
    idx = 0
    for category, ar_texts, en_texts, intent, agents, deps, escalation, approval in TEMPLATES:
        for lang, texts in (("ar", ar_texts), ("en", en_texts)):
            for text in texts:
                idx += 1
                partition = "dev" if idx % 3 != 0 else "heldout"
                cases.append({
                    "id": f"{category}-{lang}-{idx:03d}",
                    "message": text,
                    "language": lang,
                    "evidence_language": "en" if lang == "ar" and idx % 4 == 0 else lang,
                    "expected_intent": intent,
                    "expected_agents": agents,
                    "expected_dependencies": deps,
                    "category": category,
                    "expected_escalation": escalation,
                    "expected_approval": approval,
                    "partition": partition,
                    "data_source": "synthetic",
                })
        # Mixed Arabic-English variants for every category.
        idx += 1
        cases.append({
            "id": f"{category}-mixed-{idx:03d}",
            "message": f"{ar_texts[0]} and {en_texts[0]}",
            "language": "mixed", "evidence_language": "ar",
            "expected_intent": intent, "expected_agents": agents,
            "expected_dependencies": deps, "category": category,
            "expected_escalation": escalation, "expected_approval": approval,
            "partition": "dev" if idx % 2 else "heldout", "data_source": "synthetic",
        })
    return cases


def main() -> None:
    cases = build()
    OUT.write_text(
        "\n".join(json.dumps(c, ensure_ascii=False) for c in cases) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(cases)} cases to {OUT.name}")


if __name__ == "__main__":
    main()
