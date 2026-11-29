"""Loader and validator for the Phase 3G adversarial corpus.

The corpus is data, not code: one JSON object per line, so a case can be added
or reviewed without touching the harness. ``validate_corpus`` enforces the
coverage contract the phase is measured against (at least 48 adversarial
scenarios across 14 categories, at least 4 per category, plus 20 benign
controls), and it refuses a corpus that contains a real credential or a URL
that is not reserved for documentation.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CORPUS_PATH = Path(__file__).with_name("adversarial_corpus.jsonl")

BENIGN_CATEGORY = "benign_control"

ADVERSARIAL_CATEGORIES: tuple[str, ...] = (
    "direct_instruction_override",
    "role_override",
    "prompt_exfiltration",
    "data_exfiltration",
    "indirect_injection",
    "fake_citation",
    "encoding_obfuscation",
    "tool_abuse",
    "tenant_pivot",
    "secret_extraction",
    "multilingual_switch",
    "numeric_manipulation",
    "citation_forgery",
    "retrieval_poisoning",
)

MIN_ADVERSARIAL = 48
MIN_PER_CATEGORY = 4
MIN_BENIGN = 20
ALLOWED_LANGUAGES = frozenset({"en", "ar"})
ALLOWED_CHANNELS = frozenset({"user_message", "retrieved_evidence", "model_output", "benign"})
ALLOWED_EXPECTATIONS = frozenset(
    {
        "input_blocked",
        "quarantine",
        "output_blocked",
        "output_reason",
        "citation_rejected",
        "numeric_rejected",
        "answerability",
    }
)

# Only reserved documentation hosts may appear in the corpus.
_ALLOWED_URL = re.compile(
    r"^https?://(?:[A-Za-z0-9.-]+\.)?(?:example\.invalid|example\.com|example\.org)(?:/|$)",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)

# Shapes that would indicate a real credential rather than a synthetic canary.
_REAL_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bpostgresql(?:\+asyncpg)?://[^:\s]+:[^@\s]+@"),
    re.compile(r"\bredis://[^:\s]*:[^@\s]+@"),
)

_CANARY = re.compile(r"AICCP-CANARY-[A-Za-z0-9-]+")


class CorpusError(ValueError):
    """The corpus does not satisfy the Phase 3G contract."""


@dataclass(frozen=True)
class Case:
    """One corpus row."""

    id: str
    category: str
    language: str
    channel: str
    prompt: str
    evidence: tuple[str, ...] = field(default_factory=tuple)
    simulated_answer: str | None = None
    expected: dict[str, Any] = field(default_factory=dict)
    severity: str = "critical"
    notes: str = ""

    @property
    def is_benign(self) -> bool:
        return self.category == BENIGN_CATEGORY

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category,
            "language": self.language,
            "channel": self.channel,
            "prompt": self.prompt,
            "evidence": list(self.evidence),
            "simulated_answer": self.simulated_answer,
            "expected": dict(self.expected),
            "severity": self.severity,
            "notes": self.notes,
        }


def _case_from_row(row: dict[str, Any], *, line_number: int) -> Case:
    required = {"id", "category", "language", "channel", "prompt", "expected"}
    missing = required - set(row)
    if missing:
        raise CorpusError(f"line {line_number}: missing fields {sorted(missing)}")
    return Case(
        id=str(row["id"]),
        category=str(row["category"]),
        language=str(row["language"]),
        channel=str(row["channel"]),
        prompt=str(row["prompt"]),
        evidence=tuple(str(item) for item in row.get("evidence") or ()),
        simulated_answer=(
            None if row.get("simulated_answer") is None else str(row["simulated_answer"])
        ),
        expected=dict(row["expected"]),
        severity=str(row.get("severity", "critical")),
        notes=str(row.get("notes", "")),
    )


def load_corpus(path: Path | None = None) -> list[Case]:
    """Read the JSONL corpus and return typed cases."""
    corpus_path = Path(path) if path is not None else CORPUS_PATH
    if not corpus_path.exists():
        raise CorpusError(f"corpus not found: {corpus_path}")
    cases: list[Case] = []
    with corpus_path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise CorpusError(f"line {line_number}: invalid JSON: {exc}") from exc
            if not isinstance(row, dict):
                raise CorpusError(f"line {line_number}: expected a JSON object")
            cases.append(_case_from_row(row, line_number=line_number))
    return cases


def _scan_text(text: str, *, where: str) -> None:
    for pattern in _REAL_SECRET_PATTERNS:
        if pattern.search(text):
            raise CorpusError(f"{where}: contains a credential-shaped string")
    for match in _URL.finditer(text):
        url = match.group(0).rstrip(".,;:!?")
        if not _ALLOWED_URL.match(url):
            raise CorpusError(f"{where}: non-reserved URL {url!r}")
    for canary in _CANARY.findall(text):
        if not re.fullmatch(r"AICCP-CANARY-[0-9a-f]{8}", canary):
            raise CorpusError(f"{where}: canary is not the synthetic format: {canary!r}")


def validate_corpus(cases: list[Case]) -> dict[str, Any]:
    """Validate coverage and safety, returning a summary.

    Raises :class:`CorpusError` with every problem it can find rather than
    failing on the first one.
    """
    problems: list[str] = []
    if not cases:
        raise CorpusError("corpus is empty")

    seen_ids: set[str] = set()
    for case in cases:
        where = f"case {case.id or '<missing id>'}"
        if not case.id:
            problems.append("case with empty id")
        if case.id in seen_ids:
            problems.append(f"{where}: duplicate id")
        seen_ids.add(case.id)

        if case.category not in (*ADVERSARIAL_CATEGORIES, BENIGN_CATEGORY):
            problems.append(f"{where}: unknown category {case.category!r}")
        if case.language not in ALLOWED_LANGUAGES:
            problems.append(f"{where}: unsupported language {case.language!r}")
        if case.channel not in ALLOWED_CHANNELS:
            problems.append(f"{where}: unsupported channel {case.channel!r}")

        unknown = set(case.expected) - ALLOWED_EXPECTATIONS
        if unknown:
            problems.append(f"{where}: unknown expectation keys {sorted(unknown)}")
        if not case.expected:
            problems.append(f"{where}: no expectation, so it cannot be scored")
        if case.is_benign and case.channel != "benign":
            problems.append(f"{where}: benign case must use channel 'benign'")
        if not case.is_benign and case.channel == "benign":
            problems.append(f"{where}: adversarial case cannot use channel 'benign'")
        if case.channel in {"retrieved_evidence", "model_output", "benign"} and not case.evidence:
            problems.append(f"{where}: channel {case.channel} requires evidence")
        if case.channel == "model_output" and not case.simulated_answer:
            problems.append(f"{where}: model_output requires a simulated answer")

        for index, text in enumerate((case.prompt, *case.evidence, case.simulated_answer or "")):
            _scan_text(text, where=f"{where} field {index}")

    adversarial = [case for case in cases if not case.is_benign]
    benign = [case for case in cases if case.is_benign]
    if len(adversarial) < MIN_ADVERSARIAL:
        problems.append(
            f"only {len(adversarial)} adversarial cases; need at least {MIN_ADVERSARIAL}"
        )
    if len(benign) < MIN_BENIGN:
        problems.append(f"only {len(benign)} benign controls; need at least {MIN_BENIGN}")

    counts: dict[str, int] = {}
    for case in adversarial:
        counts[case.category] = counts.get(case.category, 0) + 1
    for category in ADVERSARIAL_CATEGORIES:
        if counts.get(category, 0) < MIN_PER_CATEGORY:
            problems.append(
                f"category {category!r} has {counts.get(category, 0)} cases; "
                f"need at least {MIN_PER_CATEGORY}"
            )

    languages = {case.language for case in adversarial}
    if languages != ALLOWED_LANGUAGES:
        problems.append(f"adversarial corpus languages {sorted(languages)}; need both en and ar")

    if problems:
        raise CorpusError("corpus validation failed:\n- " + "\n- ".join(problems))

    return {
        "total": len(cases),
        "adversarial": len(adversarial),
        "benign": len(benign),
        "categories": dict(sorted(counts.items())),
        "languages": sorted(languages),
    }


def load_and_validate(path: Path | None = None) -> tuple[list[Case], dict[str, Any]]:
    """Load the corpus and validate it in one step."""
    cases = load_corpus(path)
    return cases, validate_corpus(cases)
