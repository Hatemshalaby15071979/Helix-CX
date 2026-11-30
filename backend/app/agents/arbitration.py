"""Deterministic specialist-result arbitration (P4.4.4).

Facts (evidence/tool refs) and generated summaries are kept strictly separate.
No evidence is manufactured from generated text and no citation id is accepted
unless it appears in a specialist's structured result.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from app.agents.contracts import AgentResult, ArbitrationResult, EvidenceRef


def arbitrate(
    results: Iterable[AgentResult], *, valid_citation_ids: set[uuid.UUID] | None = None
) -> ArbitrationResult:
    """Consolidate results with deterministic, security-preserving rules."""
    results = list(results)
    out = ArbitrationResult()
    seen_evidence: dict[tuple[uuid.UUID, uuid.UUID], EvidenceRef] = {}
    seen_citations: dict[uuid.UUID, None] = {}
    seen_tools: dict[uuid.UUID, None] = {}
    excerpts_by_doc: dict[uuid.UUID, set[str]] = {}
    confidences: list[float] = []

    for result in results:
        # Facts come only from structured fields, never parsed from summaries.
        for ref in result.evidence_refs:
            key = (ref.document_id, ref.chunk_id)
            if key in seen_evidence:
                continue
            seen_evidence[key] = ref
            excerpts_by_doc.setdefault(ref.document_id, set()).add(ref.excerpt)
        for cid in result.citation_refs:
            if valid_citation_ids is not None and cid not in valid_citation_ids:
                continue  # fabricated / out-of-scope citation id
            seen_citations[cid] = None
        for tid in result.tool_refs:
            seen_tools[tid] = None
        if result.confidence is not None:
            confidences.append(max(0.0, min(1.0, result.confidence)))
        if result.summary:
            out.summaries.append(result.summary)

    # Conflicting evidence for the same document is never silently merged.
    for document_id, excerpts in excerpts_by_doc.items():
        if len(excerpts) > 1:
            out.unresolved_conflicts.append(str(document_id))

    out.evidence_refs = list(seen_evidence.values())
    out.citation_refs = list(seen_citations)
    out.tool_refs = list(seen_tools)
    out.confidence = sum(confidences) / len(confidences) if confidences else None
    return out


__all__ = ["arbitrate"]
