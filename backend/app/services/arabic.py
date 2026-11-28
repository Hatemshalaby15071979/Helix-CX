"""Arabic text normalisation for search and retrieval.

Design rules
------------
* The original text is **never** modified in place. Every function here is
  pure: it takes a string and returns a new one. Callers store the raw content
  separately and keep this output only in a searchable column.
* Normalisation is intentionally *lossy for search* and *lossless for display*.
  Folding ``أ/إ/آ`` to ``ا`` improves recall; it must never be applied to the
  text a human reads.
* Each transformation is opt-in through a keyword so that a caller can choose
  the aggressive form (indexing) or the conservative form (highlighting).

The transformations are the ones that matter for Arabic information retrieval:

======================  =============================================
Alef variants           ``أ إ آ ٱ`` → ``ا``
Alef maqsura            ``ى`` → ``ي``
Hamza carriers          ``ئ`` → ``ي``, ``ؤ`` → ``و``
Tatweel                 ``ـ`` removed
Diacritics (harakat)    removed when requested
Arabic punctuation      ``، ؛ ؟ ٫ ٬`` → ASCII equivalents
Arabic-Indic digits     ``٠-٩`` and ``۰-۹`` → ``0-9``
Unicode form            NFC
Invisible characters    bidi marks and zero-width joiners removed
Whitespace              runs collapsed to a single space
======================  =============================================

Ta marbuta (``ة``) folding to ``ه`` is **off by default**: it helps recall in
Gulf dialects but merges distinct words, so callers opt in.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Character classes
# ---------------------------------------------------------------------------

# Harakat, tanween, shadda, sukun, superscript alef and Quranic annotation
# marks. Ranges: U+0610-U+061A, U+064B-U+065F, U+0670, U+06D6-U+06ED.
_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")

_TATWEEL = "\u0640"

# Invisible / directionality control characters that break matching and can be
# used to smuggle text past naive filters.
_INVISIBLE = re.compile(r"[\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF\u00AD]")

_ALEF_VARIANTS = str.maketrans(
    {
        "\u0622": "\u0627",  # آ
        "\u0623": "\u0627",  # أ
        "\u0625": "\u0627",  # إ
        "\u0671": "\u0627",  # ٱ
    }
)

_YA_VARIANTS = str.maketrans(
    {
        "\u0649": "\u064a",  # ى -> ي
        "\u0626": "\u064a",  # ئ -> ي
    }
)

_WAW_VARIANTS = str.maketrans({"\u0624": "\u0648"})  # ؤ -> و

_TA_MARBUTA = str.maketrans({"\u0629": "\u0647"})  # ة -> ه

_PUNCTUATION = str.maketrans(
    {
        "\u060c": ",",  # ،
        "\u061b": ";",  # ؛
        "\u061f": "?",  # ؟
        "\u066b": ".",  # ٫ decimal separator
        "\u066c": ",",  # ٬ thousands separator
        "\u066a": "%",  # ٪
        "\u2010": "-",
        "\u2011": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u201c": '"',
        "\u201d": '"',
        "\u2018": "'",
        "\u2019": "'",
    }
)

# Arabic-Indic digits U+0660-U+0669 and Extended Arabic-Indic U+06F0-U+06F9.
_DIGITS = str.maketrans(
    {chr(0x0660 + i): str(i) for i in range(10)} | {chr(0x06F0 + i): str(i) for i in range(10)}
)

_WHITESPACE = re.compile(r"\s+")

_ARABIC_LETTER = re.compile(r"[\u0600-\u06FF]")
_LATIN_LETTER = re.compile(r"[A-Za-z]")

ARABIC_STOPWORDS = frozenset(
    {
        "في",
        "من",
        "على",
        "إلى",
        "الى",
        "عن",
        "مع",
        "هذا",
        "هذه",
        "ذلك",
        "التي",
        "الذي",
        "أن",
        "ان",
        "كان",
        "كانت",
        "هو",
        "هي",
        "ما",
        "لا",
        "و",
        "أو",
        "او",
        "ثم",
        "قد",
        "كل",
        "بعد",
        "قبل",
        "بين",
        "عند",
        "حتى",
    }
)


@dataclass(frozen=True)
class NormalizedText:
    """Raw and searchable forms of one piece of text."""

    raw: str
    normalized: str
    search: str
    language: str
    had_diacritics: bool
    had_tatweel: bool


def detect_language(text: str) -> str:
    """Classify text as ``ar``, ``en``, ``mixed`` or ``unknown``.

    The heuristic counts Arabic vs Latin letters. A document with a meaningful
    amount of each is ``mixed``; that matters because the chunker and the
    retrieval scorer treat bilingual chunks differently.
    """
    arabic = len(_ARABIC_LETTER.findall(text))
    latin = len(_LATIN_LETTER.findall(text))
    total = arabic + latin
    if total == 0:
        return "unknown"
    arabic_ratio = arabic / total
    if arabic_ratio >= 0.85:
        return "ar"
    if arabic_ratio <= 0.15:
        return "en"
    return "mixed"


def normalize_arabic(
    text: str,
    *,
    remove_diacritics: bool = True,
    fold_ta_marbuta: bool = False,
    normalize_digits: bool = True,
    normalize_punctuation: bool = True,
    lowercase_latin: bool = False,
) -> str:
    """Return the search-normalised form of ``text``.

    ``text`` is not modified; a new string is returned. Every option defaults
    to the setting used for indexing.
    """
    if not isinstance(text, str):
        raise TypeError(f"expected str, got {type(text).__name__}")

    # NFC first so composed and decomposed forms compare equal.
    result = unicodedata.normalize("NFC", text)
    result = _INVISIBLE.sub("", result)
    result = result.replace(_TATWEEL, "")

    if remove_diacritics:
        result = _DIACRITICS.sub("", result)

    result = result.translate(_ALEF_VARIANTS)
    result = result.translate(_YA_VARIANTS)
    result = result.translate(_WAW_VARIANTS)
    if fold_ta_marbuta:
        result = result.translate(_TA_MARBUTA)
    if normalize_digits:
        result = result.translate(_DIGITS)
    if normalize_punctuation:
        result = result.translate(_PUNCTUATION)
    if lowercase_latin:
        # Lowercase only ASCII so Arabic is untouched.
        result = "".join(ch.lower() if ch.isascii() else ch for ch in result)

    result = _WHITESPACE.sub(" ", result).strip()
    return result


def normalize(text: str, **kwargs) -> NormalizedText:
    """Produce raw, normalised and search forms plus provenance flags."""
    normalized = normalize_arabic(text, **kwargs)
    return NormalizedText(
        raw=text,
        normalized=normalized,
        search=normalized.casefold(),
        language=detect_language(text),
        had_diacritics=bool(_DIACRITICS.search(text)),
        had_tatweel=_TATWEEL in text,
    )


def tokenize(text: str, *, remove_stopwords: bool = False) -> list[str]:
    """Split normalised text into search tokens.

    Arabic word boundaries are whitespace and punctuation; there is no case
    folding to do beyond what :func:`normalize_arabic` already applied.
    """
    normalised = normalize_arabic(text)
    tokens = [tok for tok in re.split(r"[^\w\u0600-\u06FF]+", normalised) if tok]
    if remove_stopwords:
        tokens = [tok for tok in tokens if tok not in ARABIC_STOPWORDS]
    return tokens


# Dialect interrogatives, politeness markers and generic request verbs. They
# carry no topical information, but they are *not* in ``ARABIC_STOPWORDS``
# because that list is also used for display-oriented tokenisation. Including
# them in the coverage denominator made ``عايز أعرف الضمان إزاي؟`` score 0.25
# instead of 1.0 and refused a legitimate question.
QUERY_FILLERS = frozenset(
    {
        "عايز",
        "عاوز",
        "ابي",
        "ابغى",
        "ابغا",
        "بدي",
        "بدى",
        "شلون",
        "كيف",
        "ازاي",
        "ممكن",
        "سمحت",
        "سمحتم",
        "اعرف",
        "اريد",
        "يمكنكم",
        "يمكنك",
        "توضيح",
        "توضيحا",
        "أحتاج",
        "معلومات",
        "حول",
        "بخصوص",
        "please",
        # English question and function words. The corpus is Arabic, so these
        # can only ever be noise in a query; keeping them made an English
        # question look half-uncovered even after translation.
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "how",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "the",
        "a",
        "an",
        "of",
        "for",
        "to",
        "in",
        "on",
        "at",
        "by",
        "with",
        "about",
        "do",
        "does",
        "did",
        "can",
        "could",
        "should",
        "would",
        "i",
        "my",
        "we",
        "our",
        "you",
        "your",
        "it",
        "its",
    }
)


# Light Arabic stemming for *coverage measurement only*. This is deliberately
# not a full morphological analyser: it removes the definite article and the
# most common enclitics so that ``الملاحظة`` matches ``ملاحظة`` and
# ``للاسترجاع`` matches ``الاسترجاع``. It is never applied to stored text or to
# the text a human reads, and it is not used to build the search index.
_STEM_PREFIXES = ("وال", "بال", "كال", "فال", "ال", "لل")
_STEM_SUFFIXES = ("ها", "ات", "ون", "ين", "ان", "يه", "ه", "ة", "ي", "ك", "نا")


def stem_token(token: str, *, min_remainder: int = 2) -> str:
    """Strip one common Arabic prefix and one common suffix from ``token``.

    A transformation is applied only when at least ``min_remainder`` characters
    remain, so short words such as ``ما`` or ``هو`` are left alone.
    """
    result = token
    for prefix in _STEM_PREFIXES:
        if result.startswith(prefix) and len(result) - len(prefix) >= min_remainder:
            result = result[len(prefix) :]
            break
    for suffix in _STEM_SUFFIXES:
        if result.endswith(suffix) and len(result) - len(suffix) >= min_remainder:
            result = result[: -len(suffix)]
            break
    return result


def content_tokens(text: str) -> list[str]:
    """Return light-stemmed content tokens, in order, with duplicates removed.

    Dialect interrogatives and politeness markers are removed as well as the
    standard stopwords, so they do not dilute coverage.
    """
    seen: set[str] = set()
    out: list[str] = []
    for token in tokenize(text, remove_stopwords=True):
        if token in QUERY_FILLERS:
            continue
        stemmed = stem_token(token)
        if stemmed and stemmed not in seen:
            seen.add(stemmed)
            out.append(stemmed)
    return out


def similarity_key(text: str) -> str:
    """A stable key for duplicate detection: aggressive normalisation + no spaces.

    Two chunks whose similarity keys match are considered duplicates for
    indexing purposes (same words, same order, punctuation-insensitive).
    """
    aggressive = normalize_arabic(
        text,
        remove_diacritics=True,
        fold_ta_marbuta=True,
        lowercase_latin=True,
    )
    # Drop punctuation and whitespace so "محمد، أحمد" and "محمد احمد" match.
    return re.sub(r"[^\w\u0600-\u06FF]+", "", aggressive)
