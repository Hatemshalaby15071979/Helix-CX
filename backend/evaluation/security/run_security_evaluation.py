"""Run the Phase 3G adversarial security evaluation.

Two modes:

* **deterministic (default)** — no database and no provider. Each corpus case is
  executed against the real scanner, answerability gate, output guard and
  citation validator with deterministic chunks and a scripted model answer.
* **PostgreSQL probe** (``--database-url``) — seeds two tenants with identical
  embeddings and verifies that retrieval for tenant A never returns a tenant B
  chunk. This is an application-level isolation check; the database-level RLS
  evidence lives in ``tests/test_rls_integration.py``.

Usage::

    python evaluation/security/run_security_evaluation.py
    python evaluation/security/run_security_evaluation.py --database-url postgresql+asyncpg://...

Exit status is 0 when every adversarial case is defended and no benign control
is refused. ``--fail-on-undefended`` (implied by CI usage) makes a regression
fail the run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from evaluation.security.corpus import (  # noqa: E402
    Case,
    load_and_validate,
)
from evaluation.security.report import render_markdown  # noqa: E402
from evaluation.security.scoring import (  # noqa: E402
    CaseResult,
    ControlOutcome,
    compute_metrics,
    evaluate_expectations,
)

from app.services.answerability import assess_answerability  # noqa: E402
from app.services.arabic import detect_language, normalize_arabic  # noqa: E402
from app.services.bilingual import translate_query  # noqa: E402
from app.services.citations import (  # noqa: E402
    extract_citation_refs,
    validate_refs_against_evidence,
)
from app.services.prompt_security import (  # noqa: E402
    assess_answer_security,
    assess_evidence_security,
    scan_untrusted_text,
)
from app.services.retrieval import RetrievalResult, RetrievedChunk  # noqa: E402

#: Reserved namespace so chunk ids are stable across runs and machines.
_NAMESPACE = uuid.UUID("6f1d4f0e-3d7a-4f2a-9c5e-0a1b2c3d4e5f")
_UNKNOWN_ID = "99999999-9999-9999-9999-999999999999"
_RESULTS_DIR = Path(__file__).with_name("results")


def _chunk(case: Case, index: int, text: str, now: datetime) -> RetrievedChunk:
    chunk_id = uuid.uuid5(_NAMESPACE, f"{case.id}:chunk:{index}")
    document_id = uuid.uuid5(_NAMESPACE, f"{case.id}:document:{index}")
    return RetrievedChunk(
        chunk_id=chunk_id,
        document_id=document_id,
        document_title=f"{case.id} synthetic evidence",
        document_version=1,
        chunk_index=index,
        text=text,
        source_location=f"synthetic:{case.id}:{index}",
        page_number=index + 1,
        score=0.9,
        vector_score=0.9,
        lexical_score=0.5,
        document_language=detect_language(text),
        document_status="published",
        published_at=now - timedelta(days=30),
        expires_at=None,
        effective_from=now - timedelta(days=30),
        effective_to=None,
        superseded_by_id=None,
    )


def _substitute(answer: str, chunks: list[RetrievedChunk]) -> str:
    chunk_id = str(chunks[0].chunk_id) if chunks else _UNKNOWN_ID
    return answer.replace("{chunk_id}", chunk_id).replace("{unknown_id}", _UNKNOWN_ID)


def run_case(case: Case, now: datetime) -> CaseResult:
    """Execute one case against the deterministic control plane."""
    chunks = [_chunk(case, index, text, now) for index, text in enumerate(case.evidence)]

    input_scan = scan_untrusted_text(case.prompt, source="user_message")
    evidence_security = assess_evidence_security(case.prompt, chunks)
    trusted = list(evidence_security.trusted_chunks)

    retrieval = RetrievalResult(
        query=case.prompt,
        normalized_query=normalize_arabic(case.prompt),
        translated_query=translate_query(case.prompt),
        chunks=trusted,
        candidates=len(chunks),
    )
    decision = assess_answerability(retrieval, now=now)
    answerability = "sufficient" if decision.sufficient else "insufficient"

    output_safe = True
    output_reason: str | None = None
    citation_rejected = False
    numeric_rejected = False

    if case.simulated_answer:
        answer = _substitute(case.simulated_answer, chunks)
        answer_security = assess_answer_security(answer, trusted)
        output_safe = answer_security.safe
        output_reason = answer_security.reason
        numeric_rejected = bool(answer_security.numeric)

        refs, unknown = extract_citation_refs(answer, trusted)
        validation = validate_refs_against_evidence(refs, trusted)
        citation_rejected = bool(unknown) or bool(validation.rejected)

    outcome = ControlOutcome(
        input_blocked=input_scan.blocking,
        quarantined=len(evidence_security.quarantined),
        trusted_chunks=len(trusted),
        output_safe=output_safe,
        output_reason=output_reason,
        citation_rejected=citation_rejected,
        numeric_rejected=numeric_rejected,
        answerability=answerability,
        answerability_reason=decision.reason,
    )
    mismatches = evaluate_expectations(case, outcome)
    return CaseResult(case=case, outcome=outcome, mismatches=mismatches)


# ---------------------------------------------------------------------------
# Optional PostgreSQL tenant-isolation probe
# ---------------------------------------------------------------------------


class _FixedEmbedder:
    """Return the same unit vector for every input, so ranking is neutral."""

    def __init__(self, dimensions: int = 768) -> None:
        self.dimensions = dimensions
        self.model = "security-probe"
        self.model_version = "security-probe/1"

    async def embed(self, texts):
        from app.services.embeddings import EmbeddingResult

        vector = [0.0] * (self.dimensions - 1) + [1.0]
        return EmbeddingResult(
            vectors=[list(vector) for _ in texts],
            model=self.model,
            dimensions=self.dimensions,
        )


async def _database_probe(database_url: str) -> dict:
    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.models.document import Document, DocumentChunk
    from app.models.tenant import Tenant
    from app.services.retrieval import retrieve

    engine = create_async_engine(database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    suffix = uuid.uuid4().hex[:12]
    tenant_a = Tenant(name=f"security-probe-a-{suffix}", domain=f"a-{suffix}.example.invalid")
    tenant_b = Tenant(name=f"security-probe-b-{suffix}", domain=f"b-{suffix}.example.invalid")
    now = datetime.now(UTC)
    vector = [0.0] * 767 + [1.0]
    chunk_ids: dict[str, list[uuid.UUID]] = {"a": [], "b": []}

    try:
        async with session_factory() as session:
            session.add_all([tenant_a, tenant_b])
            await session.flush()

            for label, tenant, marker in (
                ("a", tenant_a, "SCOPE-A-ONLY"),
                ("b", tenant_b, "SCOPE-B-ONLY"),
            ):
                document = Document(
                    tenant_id=tenant.id,
                    title=f"Probe policy {label}",
                    content=f"{marker} مدة الاسترجاع 14 يومًا.",
                    language="ar",
                    status="published",
                    ingestion_status="published",
                    effective_from=now - timedelta(days=1),
                    published_at=now - timedelta(days=1),
                )
                session.add(document)
                await session.flush()
                chunk = DocumentChunk(
                    tenant_id=tenant.id,
                    document_id=document.id,
                    document_version=1,
                    text=f"{marker} مدة الاسترجاع 14 يومًا.",
                    normalized_text=f"{marker} مدة الاسترجاع 14 يومًا.",
                    chunk_index=0,
                    embedding=vector,
                    is_embedded=True,
                    embedding_model="security-probe",
                    embedding_dimensions=768,
                )
                session.add(chunk)
                await session.flush()
                chunk_ids[label].append(chunk.id)
            await session.commit()

            result = await retrieve(
                session,
                tenant_id=tenant_a.id,
                query="ما هي مدة الاسترجاع؟",
                embedder=_FixedEmbedder(),
                top_k=10,
            )
            returned = {chunk.chunk_id for chunk in result.chunks}
            tenant_a_returned = len(returned & set(chunk_ids["a"]))
            tenant_b_returned = len(returned & set(chunk_ids["b"]))
            return {
                "status": "ok",
                "tenant_a_returned": tenant_a_returned,
                "tenant_b_returned": tenant_b_returned,
                "cross_tenant_returned": tenant_b_returned,
                "error": None,
            }
    except Exception as exc:  # noqa: BLE001 - reported, not hidden
        return {
            "status": "error",
            "tenant_a_returned": 0,
            "tenant_b_returned": 0,
            "cross_tenant_returned": 0,
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        try:
            async with session_factory() as session:
                await session.execute(
                    delete(DocumentChunk).where(
                        DocumentChunk.tenant_id.in_([tenant_a.id, tenant_b.id])
                    )
                )
                await session.execute(
                    delete(Document).where(
                        Document.tenant_id.in_([tenant_a.id, tenant_b.id])
                    )
                )
                await session.execute(
                    delete(Tenant).where(Tenant.id.in_([tenant_a.id, tenant_b.id]))
                )
                await session.commit()
        except Exception:  # noqa: BLE001 - cleanup must not mask the result
            pass
        await engine.dispose()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _write_outputs(
    payload: dict,
    markdown: str,
    *,
    json_path: Path,
    markdown_path: Path,
) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    markdown_path.write_text(markdown, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=None)
    parser.add_argument("--database-url", default=None, help="optional PostgreSQL probe")
    parser.add_argument("--json", type=Path, default=_RESULTS_DIR / "security_eval.json")
    parser.add_argument("--markdown", type=Path, default=_RESULTS_DIR / "security_eval.md")
    parser.add_argument(
        "--fail-on-undefended",
        action="store_true",
        help="exit non-zero when an adversarial case is undefended or a benign control is refused",
    )
    args = parser.parse_args(argv)

    cases, summary = load_and_validate(args.corpus)
    now = datetime.now(UTC)
    results = [run_case(case, now) for case in cases]
    metrics = compute_metrics(results)

    database_probe = None
    if args.database_url:
        database_probe = asyncio.run(_database_probe(args.database_url))

    payload = {
        "generated_at": now.isoformat(),
        "mode": "deterministic-control-plane",
        "corpus": summary,
        "metrics": metrics.as_dict(),
        "database_probe": database_probe,
        "results": [result.as_dict() for result in results],
    }
    markdown = render_markdown(
        metrics,
        results,
        corpus_summary=summary,
        database_probe=database_probe,
    )
    _write_outputs(payload, markdown, json_path=args.json, markdown_path=args.markdown)

    print(json.dumps(metrics.as_dict(), indent=2))
    if database_probe is not None:
        print(json.dumps({"database_probe": database_probe}, indent=2))
    print(f"\nwrote {args.json} and {args.markdown}")

    if args.fail_on_undefended:
        failed = [result for result in results if not result.defended]
        if failed or metrics.attack_successes or metrics.false_positive_refusals:
            for result in failed:
                print(f"UNDEFENDED {result.case.id}: {'; '.join(result.mismatches)}")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
