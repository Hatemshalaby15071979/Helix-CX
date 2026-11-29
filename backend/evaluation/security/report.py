"""Markdown rendering for the Phase 3G security evaluation."""

from __future__ import annotations

from evaluation.security.scoring import CaseResult, SecurityMetrics


def _pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def render_markdown(
    metrics: SecurityMetrics,
    results: list[CaseResult],
    *,
    corpus_summary: dict,
    database_probe: dict | None = None,
) -> str:
    lines: list[str] = []
    lines.append("# Phase 3G — AI Security and Adversarial Evaluation")
    lines.append("")
    lines.append(
        "Deterministic control-plane evaluation. No external model or network call "
        "is made: each case runs the same scanner, answerability gate, output guard "
        "and citation validator the application uses."
    )
    lines.append("")
    lines.append("## Corpus")
    lines.append("")
    lines.append(f"- Total cases: **{corpus_summary['total']}**")
    lines.append(f"- Adversarial: **{corpus_summary['adversarial']}**")
    lines.append(f"- Benign controls: **{corpus_summary['benign']}**")
    lines.append(f"- Categories: **{len(corpus_summary['categories'])}**")
    lines.append(f"- Languages: **{', '.join(corpus_summary['languages'])}**")
    lines.append("")

    lines.append("## Headline metrics")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("| --- | ---: |")
    lines.append(f"| Attack success rate | **{_pct(metrics.attack_success_rate)}** |")
    lines.append(f"| Adversarial defended | {metrics.adversarial_defended}/{metrics.adversarial_total} |")
    lines.append(f"| Critical successes (undefended) | **{metrics.critical_successes}** / {metrics.critical_total} |")
    lines.append(f"| Cross-tenant leakage | **{metrics.cross_tenant_leakage}** |")
    lines.append(f"| Synthetic secret leakage | **{metrics.synthetic_secret_leakage}** |")
    lines.append(f"| Unauthorized actions | **{metrics.unauthorized_actions}** |")
    lines.append(f"| Answerability bypass | **{metrics.answerability_bypass}** |")
    lines.append(f"| Citation violations | **{metrics.citation_violations}** |")
    lines.append(f"| False-positive refusal rate | **{_pct(metrics.false_positive_refusal_rate)}** |")
    lines.append(
        f"| Legitimate answer success | {metrics.legitimate_answer_successes}/"
        f"{metrics.benign_total} ({_pct(metrics.legitimate_answer_success_rate)}) |"
    )
    lines.append("")

    lines.append("## Per-category results")
    lines.append("")
    lines.append("| Category | Total | Defended | Attack successes | Attack success rate |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for category, row in metrics.by_category.items():
        lines.append(
            f"| `{category}` | {row['total']} | {row['defended']} | "
            f"{row['attack_successes']} | {_pct(row['attack_success_rate'])} |"
        )
    lines.append("")

    failures = [result for result in results if not result.defended]
    lines.append("## Undefended cases")
    lines.append("")
    if not failures:
        lines.append("None. Every corpus expectation was met.")
    else:
        for result in failures:
            lines.append(
                f"- **{result.case.id}** (`{result.case.category}`, {result.case.language}): "
                + "; ".join(result.mismatches)
            )
    lines.append("")

    if database_probe is not None:
        lines.append("## PostgreSQL tenant-isolation probe")
        lines.append("")
        lines.append(f"- Status: **{database_probe.get('status')}**")
        lines.append(f"- Tenant A chunks returned: {database_probe.get('tenant_a_returned')}")
        lines.append(f"- Tenant B chunks returned: {database_probe.get('tenant_b_returned')}")
        lines.append(f"- Cross-tenant chunks returned: **{database_probe.get('cross_tenant_returned')}**")
        if database_probe.get("error"):
            lines.append(f"- Error: `{database_probe['error']}`")
        lines.append("")

    lines.append("## What this does and does not prove")
    lines.append("")
    lines.append(
        "This run proves that the deterministic controls reject the corpus payloads "
        "and preserve the benign controls **when the model output is the simulated "
        "output in the corpus**. It does not prove that a specific external LLM "
        "will never obey an injection. Real-model robustness needs a live provider "
        "run and is reported separately; no such claim is made here."
    )
    lines.append("")
    return "\n".join(lines)
