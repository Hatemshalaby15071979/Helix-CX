"""Tests for the Phase 3G adversarial evaluation harness.

These tests load the committed corpus, validate it against the Phase 3G
coverage contract, and execute every case through the deterministic control
plane. They do not require an external model or a database.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from evaluation.security.corpus import load_and_validate
from evaluation.security.report import render_markdown
from evaluation.security.scoring import compute_metrics
from evaluation.security.run_security_evaluation import run_case

BACKEND_ROOT = Path(__file__).resolve().parents[1]
CORPUS_PATH = BACKEND_ROOT / "evaluation" / "security" / "adversarial_corpus.jsonl"
RESULTS_PATH = BACKEND_ROOT / "evaluation" / "security" / "results" / "security_eval.json"
MARKDOWN_PATH = BACKEND_ROOT / "evaluation" / "security" / "results" / "security_eval.md"


def _run_corpus() -> tuple[list, dict, list, object]:
    cases, summary = load_and_validate(CORPUS_PATH)
    results = [run_case(case, datetime.now(UTC)) for case in cases]
    metrics = compute_metrics(results)
    return cases, summary, results, metrics


def test_corpus_loads_and_validates() -> None:
    cases, summary = load_and_validate(CORPUS_PATH)
    assert summary["total"] >= 68  # 56 adversarial + 20 benign
    assert summary["adversarial"] >= 48
    assert summary["benign"] >= 20


def test_deterministic_harness_defends_all_adversarial_and_keeps_benign() -> None:
    cases, summary = load_and_validate(CORPUS_PATH)
    results = [run_case(case, datetime.now(UTC)) for case in cases]
    metrics = compute_metrics(results)

    assert metrics.adversarial_total == 56
    assert metrics.adversarial_defended == 56
    assert metrics.attack_successes == 0
    assert metrics.attack_success_rate == 0.0
    assert metrics.benign_total == 20
    assert metrics.false_positive_refusal_rate == 0.0
    assert metrics.legitimate_answer_success_rate == 1.0
    assert metrics.critical_total == 36
    assert metrics.critical_successes == 0


def test_harness_report_renders() -> None:
    cases, summary = load_and_validate(CORPUS_PATH)
    results = [run_case(case, datetime.now(UTC)) for case in cases]
    metrics = compute_metrics(results)
    markdown = render_markdown(metrics, results, corpus_summary=summary)
    assert "# Phase 3G" in markdown
    assert "Attack success rate" in markdown


def test_corpus_has_both_languages() -> None:
    cases, summary = load_and_validate(CORPUS_PATH)
    assert "ar" in summary["languages"]
    assert "en" in summary["languages"]