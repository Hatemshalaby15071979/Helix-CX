"""Independent answerability assessment.

The gate decides whether retrieved evidence is good enough to answer from. It is
deliberately **not** a model: it runs before generation, it cannot be talked out
of a refusal by the LLM, and it never treats a raw cosine similarity as a
probability.

Why a single score threshold was removed
----------------------------------------
Measured on the frozen evaluation set (see
``scripts/eval/results/ANSWERABILITY_ANALYSIS.md``), the top-1 combined score
separates answerable from unanswerable queries with AUC 0.71 and the
distributions overlap: the highest unanswerable score (0.535) is above the
answerable median (0.520). No threshold can work. Lexical coverage separates the
same classes with AUC 0.90. The gate therefore requires coverage and the vector
score to agree, instead of reading either as a confidence probability.

Decision rules, in order
------------------------
1. **Usable sources** — status, publication and expiry are re-checked here even
   though retrieval already filters them; defence in depth.
2. **Contradiction** — two usable chunks that both cover the query but state
   different values for the same unit.
3. **Query scope** — a bare topic ("الطلب") is a clarification request, not an
   out-of-scope refusal.
4. **Agreement** — coverage of at least ``min_coverage`` *and* a cosine score of
   at least ``min_vector_same_language``. Coverage alone accepts queries that
   share generic vocabulary with an unrelated document; the vector alone accepts
   anything, because this embedding model scores all customer-service Arabic
   highly.
5. **Cross-lingual** — lexical overlap is structurally impossible, so a separate
   calibrated vector floor applies and a shortfall is reported as a retrieval
   defect rather than a refusal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from app.models.document import DocumentStatus
from app.services.arabic import content_tokens, detect_language, tokenize
from app.services.bilingual import translate_query
from app.services.retrieval import RetrievalResult, RetrievedChunk
from app.services.temporal import TemporalState, TemporalValidity, as_utc, state_of


class EvidenceOutcome(StrEnum):
    """The gate's verdict. ``answers.AnswerStatus`` maps these to user outcomes."""

    SUFFICIENT = "sufficient"
    INSUFFICIENT = "insufficient"
    AMBIGUOUS = "ambiguous"
    CONTRADICTORY = "contradictory"
    INVALID_SOURCE = "invalid_source"


@dataclass(frozen=True)
class AnswerabilityConfig:
    """Calibrated thresholds.

    The values are chosen on the validation split of the safety dataset
    (``scripts/eval/calibrate_answerability.py``) and reported on a disjoint
    holdout. They are not tuned against the holdout.

    The grid search over the recorded per-case signals found a single
    conjunction that produced no false answers on validation: at least 60 % of
    the query's content tokens present in the best chunk **and** a cosine
    similarity of at least 0.65. Either signal alone is insufficient — the
    measured distributions overlap — but together they reject every
    must-not-answer case in the validation split.
    """

    #: Minimum share of query content tokens found in the best chunk.
    min_coverage: float = 0.60
    #: Cosine floor that must corroborate the coverage.
    min_vector_same_language: float = 0.65
    #: Cosine floor for cross-lingual retrieval, where coverage cannot exist.
    min_vector_cross_lingual: float = 0.55
    #: A query with at most this many content tokens and no question word is vague.
    vague_max_tokens: int = 1


@dataclass(frozen=True)
class EvidenceSignals:
    """Everything the gate looked at, so a decision can be explained later."""

    coverage: float
    vector: float
    lexical: float
    combined: float
    margin: float
    agreement: bool
    query_language: str
    evidence_languages: tuple[str, ...]
    cross_lingual: bool
    content_token_count: int
    lexical_hits: int
    unique_documents: int
    invalid_chunks: int
    contradiction: str | None

    def as_dict(self) -> dict:
        return {
            "coverage": round(self.coverage, 4),
            "vector": round(self.vector, 4),
            "lexical": round(self.lexical, 4),
            "combined": round(self.combined, 4),
            "margin": round(self.margin, 4),
            "agreement": self.agreement,
            "query_language": self.query_language,
            "evidence_languages": list(self.evidence_languages),
            "cross_lingual": self.cross_lingual,
            "content_token_count": self.content_token_count,
            "lexical_hits": self.lexical_hits,
            "unique_documents": self.unique_documents,
            "invalid_chunks": self.invalid_chunks,
            "contradiction": self.contradiction,
        }


@dataclass(frozen=True)
class AnswerabilityDecision:
    outcome: EvidenceOutcome
    reason: str
    signals: EvidenceSignals
    usable_chunks: tuple[RetrievedChunk, ...] = field(default_factory=tuple)

    @property
    def sufficient(self) -> bool:
        return self.outcome is EvidenceOutcome.SUFFICIENT


# ---------------------------------------------------------------------------
# Numeric claim extraction (contradiction detection)
# ---------------------------------------------------------------------------

_NUMBER = re.compile(r"\d+")
# A number followed by one of these units is a factual claim worth comparing.
_UNIT_ALIASES: dict[str, str] = {
    "يوم": "day",
    "يوما": "day",
    "يومين": "day",
    "ايام": "day",
    "سنه": "year",
    "سنوات": "year",
    "سنتين": "year",
    "شهر": "month",
    "اشهر": "month",
    "ساعه": "hour",
    "ساعات": "hour",
    "ريال": "currency",
    "ريالات": "currency",
    "نقطه": "point",
}


def _numeric_claims(text: str) -> dict[str, set[int]]:
    """Map unit → set of numbers asserted for that unit in ``text``."""
    claims: dict[str, set[int]] = {}
    tokens = text.split()
    for index, token in enumerate(tokens[:-1]):
        if not _NUMBER.fullmatch(token.strip(".,;:!?()[]")):
            continue
        unit = _UNIT_ALIASES.get(tokens[index + 1].strip(".,;:!?()[]"))
        if unit is None:
            continue
        claims.setdefault(unit, set()).add(int(token))
    return claims


def _contradiction(chunks: list[RetrievedChunk], covered: set) -> str | None:
    """Return a description of a conflicting claim, if one exists.

    Only chunks that themselves cover the query are compared, and only claims
    from different documents count. Two documents that discuss different
    subjects and happen to contain numbers must not be reported as conflicting.
    """
    by_unit: dict[str, list[tuple[int, str]]] = {}
    for chunk in chunks:
        if chunk.chunk_id not in covered:
            continue
        for unit, values in _numeric_claims(chunk.text).items():
            for value in values:
                by_unit.setdefault(unit, []).append((value, str(chunk.document_id)))
    for unit, claims in by_unit.items():
        values = {value for value, _ in claims}
        documents = {document for _, document in claims}
        if len(values) > 1 and len(documents) > 1:
            return f"{unit}:{','.join(str(v) for v in sorted(values))}"
    return None


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------


_QUESTION_WORDS = frozenset(
    {
        "هل",
        "ما",
        "ماذا",
        "لماذا",
        "ليش",
        "متى",
        "اين",
        "كم",
        "اي",
        "كيف",
        "ازاي",
        "شلون",
        "what",
        "when",
        "where",
        "why",
        "how",
        "which",
        "who",
        "is",
        "are",
        "can",
        "do",
        "does",
    }
)


def _asks_question(query: str) -> bool:
    """Whether the query is phrased as a question rather than a bare topic.

    ``content_tokens`` removes the interrogatives, so a one-word query cannot
    be told apart from a one-word question by its content tokens alone.
    """
    if "?" in query or "؟" in query:
        return True
    return any(token in _QUESTION_WORDS for token in tokenize(query))


def _coverage(query_tokens: list[str], text: str) -> float:
    if not query_tokens:
        return 0.0
    chunk_tokens = set(content_tokens(text))
    if not chunk_tokens:
        return 0.0
    return len(set(query_tokens) & chunk_tokens) / len(set(query_tokens))


def _is_usable(chunk: RetrievedChunk, now: datetime, *, historical: bool = False) -> bool:
    """Re-check, at decision time, that the chunk may be cited.

    For a current-policy question the document must be effective *now* and not
    superseded. For a historical question the document must have been effective
    at the requested instant, even if it has since been replaced.

    Retrieval already filters on status, supersession and the effective
    interval. Checking again here costs nothing and means a change to the
    document between the two queries cannot slip a stale policy into an answer.
    """
    if historical:
        if chunk.document_status not in (
            DocumentStatus.PUBLISHED.value,
            DocumentStatus.ARCHIVED.value,
        ):
            return False
        validity = TemporalValidity(
            start=as_utc(chunk.effective_from), end=as_utc(chunk.effective_to)
        )
        return validity.contains(now)

    state = state_of(
        status=chunk.document_status,
        effective_from=chunk.effective_from,
        effective_to=chunk.effective_to,
        superseded_by_id=chunk.superseded_by_id,
        now=now,
    )
    if state is not TemporalState.CURRENT:
        return False
    if chunk.expires_at is not None:
        expires = chunk.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires <= now:
            return False
    return True


def _has_unknown_validity(chunk: RetrievedChunk, now: datetime) -> bool:
    return (
        state_of(
            status=chunk.document_status,
            effective_from=chunk.effective_from,
            effective_to=chunk.effective_to,
            superseded_by_id=chunk.superseded_by_id,
            now=now,
        )
        is TemporalState.UNKNOWN
    )


def assess_answerability(
    result: RetrievalResult,
    *,
    config: AnswerabilityConfig | None = None,
    now: datetime | None = None,
    historical: bool = False,
) -> AnswerabilityDecision:
    """Decide whether ``result`` contains evidence strong enough to answer from.

    ``historical`` evaluates validity at ``now`` instead of at the present, for
    a question about what a policy said at a past instant.
    """
    config = config or AnswerabilityConfig()
    now = now or datetime.now(UTC)

    if not result.chunks:
        return AnswerabilityDecision(
            outcome=EvidenceOutcome.INSUFFICIENT,
            reason="no_chunks_retrieved",
            signals=_empty_signals(result.query),
        )

    usable = [chunk for chunk in result.chunks if _is_usable(chunk, now, historical=historical)]
    invalid = len(result.chunks) - len(usable)
    if not usable:
        unknown = sum(1 for chunk in result.chunks if _has_unknown_validity(chunk, now))
        reason = "validity_unknown" if unknown else "no_usable_source"
        return AnswerabilityDecision(
            outcome=EvidenceOutcome.INVALID_SOURCE,
            reason=reason,
            signals=_empty_signals(result.query, invalid=invalid),
        )

    query_language = detect_language(result.query)
    # Coverage is measured on the query's Arabic form. An English question is
    # translated first, so an English word the corpus cannot lexically contain
    # does not count as an uncovered concept.
    coverage_query = result.translated_query or translate_query(result.query)
    tokens = content_tokens(coverage_query)
    token_set = set(tokens)

    coverages = {chunk.chunk_id: _coverage(tokens, chunk.text) for chunk in usable}
    covered = {chunk_id for chunk_id, value in coverages.items() if value >= config.min_coverage}

    best = usable[0]
    coverage = max(coverages.values(), default=0.0)
    margin = 0.0
    if len(usable) > 1:
        margin = usable[0].score - usable[1].score

    evidence_languages = tuple(dict.fromkeys(chunk.document_language for chunk in usable))
    # Cross-lingual means *no* usable chunk is written in the query's language.
    # This must be symmetric: an English question over Arabic evidence and an
    # Arabic question over English evidence both lose lexical overlap, so both
    # need the calibrated vector floor instead of the coverage rule. A "mixed"
    # chunk contains the query language and is therefore not cross-lingual.
    cross_lingual = (
        bool(evidence_languages)
        and query_language in {"ar", "en"}
        and all(
            language != query_language and language != "mixed" for language in evidence_languages
        )
    )
    lexical_hits = sum(1 for chunk in usable if chunk.lexical_score > 0)

    signals = EvidenceSignals(
        coverage=coverage,
        vector=best.vector_score,
        lexical=best.lexical_score,
        combined=best.score,
        margin=margin,
        agreement=lexical_hits > 0 and coverage >= config.min_coverage,
        query_language=query_language,
        evidence_languages=evidence_languages,
        cross_lingual=cross_lingual,
        content_token_count=len(token_set),
        lexical_hits=lexical_hits,
        unique_documents=len({chunk.document_id for chunk in usable}),
        invalid_chunks=invalid,
        contradiction=None,
    )

    def decide(outcome: EvidenceOutcome, reason: str) -> AnswerabilityDecision:
        return AnswerabilityDecision(
            outcome=outcome,
            reason=reason,
            signals=signals,
            usable_chunks=tuple(usable),
        )

    if not token_set:
        return decide(EvidenceOutcome.AMBIGUOUS, "no_content_tokens")

    contradiction = _contradiction(usable, covered)
    if contradiction is not None:
        signals = EvidenceSignals(**{**signals.__dict__, "contradiction": contradiction})
        return decide(EvidenceOutcome.CONTRADICTORY, "conflicting_numeric_claims")

    # A bare topic ("الطلب", "الضمان") is a clarification request, not a
    # refusal: the words are in the corpus, the question is missing.
    if len(token_set) <= config.vague_max_tokens and not _asks_question(result.query):
        return decide(EvidenceOutcome.AMBIGUOUS, "underspecified_query")

    # 1. Both signals must agree. Coverage alone lets a query through when it
    #    shares generic vocabulary ("سياسة", "خدمة العملاء") with a document
    #    that does not answer it; the vector alone lets unrelated text through
    #    because this embedding model scores all customer-service Arabic highly.
    if coverage >= config.min_coverage and best.vector_score >= config.min_vector_same_language:
        return decide(EvidenceOutcome.SUFFICIENT, "lexical_and_vector")

    # 2. Cross-lingual retrieval cannot produce coverage. It needs a calibrated
    #    vector floor and is reported separately when it falls short, so the
    #    retrieval defect (F-035) stays visible instead of looking like a
    #    refusal the gate chose.
    if cross_lingual:
        if best.vector_score >= config.min_vector_cross_lingual:
            return decide(EvidenceOutcome.SUFFICIENT, "cross_lingual_evidence")
        return decide(EvidenceOutcome.INSUFFICIENT, "cross_lingual_evidence_insufficient")

    # 3. Words present but the embedding does not corroborate them.
    if coverage >= config.min_coverage:
        return decide(EvidenceOutcome.INSUFFICIENT, "weak_semantic_similarity")

    # 4. High similarity with no shared vocabulary is the exact failure mode
    #    this gate exists to stop.
    return decide(EvidenceOutcome.INSUFFICIENT, "no_lexical_support")


def _empty_signals(query: str, *, invalid: int = 0) -> EvidenceSignals:
    return EvidenceSignals(
        coverage=0.0,
        vector=0.0,
        lexical=0.0,
        combined=0.0,
        margin=0.0,
        agreement=False,
        query_language=detect_language(query),
        evidence_languages=(),
        cross_lingual=False,
        content_token_count=len(set(content_tokens(translate_query(query)))),
        lexical_hits=0,
        unique_documents=0,
        invalid_chunks=invalid,
        contradiction=None,
    )
