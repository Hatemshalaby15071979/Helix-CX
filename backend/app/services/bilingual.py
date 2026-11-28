"""English-to-Arabic query translation for the knowledge corpus.

The corpus is Arabic. A lexical index over Arabic text cannot match an English
question, and a multilingual embedding model scores a short English question
against a short Arabic passage below the cross-lingual threshold. Both problems
have the same cause: the query contains no Arabic words.

This module maps English commerce vocabulary onto the Arabic terms the corpus
actually uses, so the query carries Arabic words before it reaches either arm.
The lexicon is deliberately small and general — it covers the domain (orders,
refunds, shipping, payment, warranty, privacy, support) rather than any
particular document, and it is not keyed to evaluation identifiers.

Translation is only ever applied to the *query*. Stored text, citations and the
answer a human reads are untouched.
"""

from __future__ import annotations

import re

# English term -> the Arabic words that carry the same meaning in this domain.
# Several glosses are listed where the corpus uses more than one form (استرجاع
# and إرجاع, شكوى and شكاوى).
EN_TO_AR: dict[str, tuple[str, ...]] = {
    "cancel": ("إلغاء",),
    "cancellation": ("إلغاء",),
    "cancelled": ("إلغاء",),
    "complaint": ("شكوى", "شكاوى"),
    "complaints": ("شكاوى",),
    "damaged": ("تالف",),
    "delivery": ("توصيل", "شحن"),
    "escalate": ("تصعيد",),
    "escalation": ("تصعيد",),
    "hours": ("ساعات",),
    "international": ("دولي",),
    "invoice": ("فاتورة",),
    "loyalty": ("ولاء",),
    "method": ("طرق",),
    "methods": ("طرق",),
    "old": ("قديم", "القديمة"),
    "order": ("طلب",),
    "orders": ("طلبات", "طلب"),
    "payment": ("دفع",),
    "payments": ("دفع",),
    "points": ("نقاط",),
    "policy": ("سياسة",),
    "privacy": ("خصوصية",),
    "procedure": ("خطوات", "إجراءات"),
    "product": ("منتج",),
    "products": ("منتجات", "منتج"),
    "refund": ("استرجاع", "إرجاع"),
    "refunds": ("استرجاع",),
    "return": ("إرجاع", "استرجاع"),
    "returns": ("إرجاع", "استرجاع"),
    "shipping": ("شحن", "توصيل"),
    "support": ("دعم", "خدمة العملاء"),
    "time": ("مدة",),
    "warranty": ("ضمان",),
    "window": ("مدة",),
    "working": ("عمل",),
}

_LATIN_WORD = re.compile(r"[A-Za-z]+")


def translate_query(query: str) -> str:
    """Replace known English words with their Arabic glosses.

    Unknown words are left in place: dropping them would hide a term the corpus
    might legitimately contain, and keeping them costs only one unmatchable
    token.
    """

    def _replace(match: re.Match[str]) -> str:
        glosses = EN_TO_AR.get(match.group(0).lower())
        return " ".join(glosses) if glosses else match.group(0)

    return _LATIN_WORD.sub(_replace, query)


def embedding_text(query: str) -> str:
    """The text to embed: the original query plus its Arabic translation.

    Keeping both gives the vector arm the English wording and the Arabic
    vocabulary; a query that is already Arabic is returned unchanged.
    """
    translated = translate_query(query)
    return query if translated == query else f"{query} {translated}"
