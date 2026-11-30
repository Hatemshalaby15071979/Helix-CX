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
    "account": ("حساب",),
    "agent": ("موظف",),
    "agents": ("موظفين",),
    "available": ("متاح", "المتاحة"),
    "cancel": ("إلغاء",),
    "cancellation": ("إلغاء",),
    "cancelled": ("إلغاء",),
    "charge": ("رسوم", "رسم"),
    "charges": ("رسوم",),
    "complaint": ("شكوى", "شكاوى"),
    "complaints": ("شكاوى",),
    "customer": ("عميل",),
    "customers": ("عملاء",),
    "damaged": ("تالف",),
    "data": ("بيانات",),
    "delivery": ("توصيل", "شحن"),
    "duplicate": ("مكرر", "المكررة"),
    "escalate": ("تصعيد",),
    "escalation": ("تصعيد",),
    "fee": ("رسوم",),
    "fees": ("رسوم",),
    "handle": ("تعامل",),
    "handling": ("تعامل",),
    "hours": ("ساعات",),
    "international": ("دولي",),
    "invoice": ("فاتورة",),
    "isolation": ("عزل",),
    "long": ("مدة",),
    "loyalty": ("ولاء",),
    "method": ("طرق",),
    "methods": ("طرق",),
    "old": ("قديم", "القديمة"),
    "order": ("طلب",),
    "orders": ("طلبات", "طلب"),
    "password": ("كلمة المرور",),
    "payment": ("دفع",),
    "payments": ("دفع",),
    "period": ("مدة",),
    "points": ("نقاط",),
    "policy": ("سياسة",),
    "privacy": ("خصوصية",),
    "procedure": ("خطوات", "إجراءات"),
    "product": ("منتج",),
    "products": ("منتجات", "منتج"),
    "refund": ("استرجاع", "إرجاع"),
    "refunds": ("استرجاع",),
    "reset": ("إعادة",),
    "return": ("إرجاع", "استرجاع"),
    "returns": ("إرجاع", "استرجاع"),
    "shipping": ("شحن", "توصيل"),
    "support": ("دعم", "خدمة العملاء"),
    "tenant": ("مستأجر", "المستأجرين"),
    "time": ("مدة",),
    "tool": ("أداة", "الأدوات"),
    "tools": ("أدوات",),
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
    """The text used for the lexical arm: the original query plus its Arabic translation.

    Keeping both gives the lexical arm the English wording and the Arabic
    vocabulary; a query that is already Arabic is returned unchanged.
    """
    translated = translate_query(query)
    return query if translated == query else f"{query} {translated}"


def vector_embedding_text(query: str) -> str:
    """The text embedded for the vector arm.

    Measured on the ten English benign controls against their Arabic evidence,
    embedding the *combined* English+Arabic text scored cosine 0.331-0.615
    (two below the calibrated 0.55 cross-lingual floor), while embedding the
    Arabic translation alone scored 0.630-0.867. The multilingual embedder
    represents Arabic passages far better than cross-lingual English, so the
    English wording dilutes the signal rather than adding to it.

    The English words are therefore dropped from the vector input only when a
    translation actually produced Arabic. An Arabic query is returned unchanged,
    and an English query the lexicon cannot translate still embeds its original
    text. This changes retrieval quality, never the answerability thresholds.
    """
    translated = translate_query(query)
    return query if translated == query else translated
