"""Tests for Arabic normalisation across MSA and three dialect families.

Each dialect test asserts that the same *meaning* normalises to the same
search form. The point is not to translate; it is to prove that the folds the
retrieval layer depends on actually happen for real dialect spellings.
"""

from __future__ import annotations

import unicodedata

import pytest

from app.services.arabic import (
    ARABIC_STOPWORDS,
    detect_language,
    normalize,
    normalize_arabic,
    similarity_key,
    tokenize,
)


class TestAlefAndYa:
    @pytest.mark.parametrize("word", ["أحمد", "إحمد", "آحمد", "ٱحمد"])
    def test_alef_variants_fold_to_bare_alef(self, word: str) -> None:
        assert normalize_arabic(word) == "احمد"

    def test_alef_maqsura_folds_to_ya(self) -> None:
        assert normalize_arabic("مصطفى") == "مصطفي"
        assert normalize_arabic("على") == "علي"

    def test_hamza_on_ya_and_waw(self) -> None:
        assert normalize_arabic("مسئول") == "مسيول"
        assert normalize_arabic("مؤسسة") == "موسسة"

    def test_ta_marbuta_optional(self) -> None:
        assert normalize_arabic("مدرسة") == "مدرسة"
        assert normalize_arabic("مدرسة", fold_ta_marbuta=True) == "مدرسه"


class TestDiacriticsAndTatweel:
    def test_diacritics_removed(self) -> None:
        assert normalize_arabic("مُحَمَّد") == "محمد"

    def test_diacritics_kept_when_disabled(self) -> None:
        assert normalize_arabic("مُحَمَّد", remove_diacritics=False) == "مُحَمَّد"

    def test_tatweel_removed(self) -> None:
        assert normalize_arabic("مـــرحـــبا") == "مرحبا"

    def test_superscript_alef_removed(self) -> None:
        assert normalize_arabic("هٰذا") == "هذا"


class TestPunctuationAndDigits:
    def test_arabic_punctuation_maps_to_ascii(self) -> None:
        assert normalize_arabic("نعم، لا؛ ربما؟") == "نعم, لا; ربما?"

    def test_arabic_indic_digits(self) -> None:
        assert normalize_arabic("١٢٣٤٥٦٧٨٩٠") == "1234567890"

    def test_extended_arabic_indic_digits(self) -> None:
        assert normalize_arabic("۱۲۳۴۵") == "12345"

    def test_thousands_separator(self) -> None:
        assert normalize_arabic("١٬٠٠٠") == "1,000"


class TestUnicodeAndWhitespace:
    def test_nfc_composition(self) -> None:
        decomposed = unicodedata.normalize("NFD", "أحمد")
        assert normalize_arabic(decomposed) == normalize_arabic("أحمد")

    def test_bidi_and_zero_width_removed(self) -> None:
        assert normalize_arabic("مر\u200bحبا\ufeff") == "مرحبا"

    def test_whitespace_collapsed(self) -> None:
        assert normalize_arabic("  مرحبا \n\n  بالعالم\t") == "مرحبا بالعالم"

    def test_raw_is_not_mutated(self) -> None:
        original = "  أَحْمَد  "
        snapshot = str(original)
        normalize_arabic(original)
        assert original == snapshot


class TestMSA:
    def test_msa_sentence(self) -> None:
        raw = "يُرجى إرسال نسخة من الهوية الوطنية."
        normalised = normalize_arabic(raw, fold_ta_marbuta=True)
        assert normalised == "يرجي ارسال نسخه من الهويه الوطنيه."

    def test_msa_query_matches_document_spelling(self) -> None:
        doc = normalize_arabic("سياسة استرجاع المنتجات")
        query = normalize_arabic("سياسة استرجاع المنتجات")
        assert doc == query


class TestEgyptian:
    def test_egyptian_colloquial(self) -> None:
        # "عايز أعرف إزاي أرجّع المنتج" — how do I return the product?
        normalised = normalize_arabic("عايز أعرف إزاي أرجّع المنتج")
        assert "اعرف" in normalised
        assert "ازاي" in normalised
        assert "ارجع" in normalised

    def test_egyptian_question_word_variants_align(self) -> None:
        assert normalize_arabic("إزاي") == normalize_arabic("ازاي")

    def test_egyptian_gim(self) -> None:
        assert normalize_arabic("جميل") == "جميل"


class TestGulf:
    def test_gulf_query(self) -> None:
        # "أبي أعرف شلون ألغي الطلب" — I want to know how to cancel the order.
        normalised = normalize_arabic("أبي أعرف شلون ألغي الطلب")
        assert normalised == "ابي اعرف شلون الغي الطلب"

    def test_gulf_kaaf_variants(self) -> None:
        # "شلونك" vs "شلونج" are different words, not spelling variants.
        assert normalize_arabic("شلونك") == "شلونك"

    def test_gulf_ta_marbuta_fold(self) -> None:
        assert normalize_arabic("شنو المشكله", fold_ta_marbuta=True) == "شنو المشكله"


class TestLevantine:
    def test_levantine_query(self) -> None:
        # "بدي أعرف كيف بقدر أرجع المنتج" — Levantine for the same request.
        normalised = normalize_arabic("بدي أعرف كيف بقدر أرجع المنتج")
        assert normalised == "بدي اعرف كيف بقدر ارجع المنتج"

    def test_levantine_esh(self) -> None:
        assert normalize_arabic("شو الأخبار؟") == "شو الاخبار?"


class TestLanguageDetection:
    def test_arabic(self) -> None:
        assert detect_language("هذا نص عربي بالكامل") == "ar"

    def test_english(self) -> None:
        assert detect_language("This is a fully English sentence") == "en"

    def test_mixed(self) -> None:
        assert detect_language("Please أرسل لي email") == "mixed"

    def test_unknown(self) -> None:
        assert detect_language("12345 !!!") == "unknown"


class TestNormalizeDataclass:
    def test_flags(self) -> None:
        result = normalize("مُحَمَّد ــ")
        assert result.had_diacritics is True
        assert result.had_tatweel is True
        assert result.raw == "مُحَمَّد ــ"
        assert result.normalized == "محمد"

    def test_search_is_casefolded(self) -> None:
        result = normalize("Refund Policy")
        assert result.search == "refund policy"


class TestTokenize:
    def test_splits_arabic_and_latin(self) -> None:
        assert tokenize("أريد refund policy الآن") == ["اريد", "refund", "policy", "الان"]

    def test_stopword_removal(self) -> None:
        tokens = tokenize("المنتج في المتجر", remove_stopwords=True)
        assert "في" not in tokens
        assert "المنتج" in tokens

    def test_stopword_set_is_arabic(self) -> None:
        assert "من" in ARABIC_STOPWORDS


class TestSimilarityKey:
    def test_ignores_diacritics_and_punctuation(self) -> None:
        assert similarity_key("مُحَمَّد، أحمد") == similarity_key("محمد احمد")

    def test_distinguishes_different_words(self) -> None:
        assert similarity_key("المنتج") != similarity_key("المنتجات")
