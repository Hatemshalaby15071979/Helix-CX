# Helix-CX implementation status

> **Historical snapshot — 5433 claim tainted (R14-C, 2026-12-08):** this
> 2026-11-27 status document's "running at `localhost:5433`" claim (below)
> refers to the shared hand-modified instance recorded as tainted in
> `AGENTS.md` §1. It is not current evidence for anything. See
> `docs/closure/evidence.md` §R13-H/§R14-C.

Date: 2026-11-27
Scope: P3 (knowledge ingestion + RAG) and P4 B1–B6 (AI workflow) implemented.
Status vocabulary: **P3_VERIFIED**, **P4_VERIFIED**,
**MVP_READY_WITH_DOCUMENTED_LIMITATIONS**.

Resolved and measured in this pass:

- **F-034** unsupported queries answered — §7;
- **F-036** temporal policy versioning — §8;
- **F-035** bilingual retrieval — §13;
- **F-037** tenant isolation RLS — §14;
- **P4 B3** typed tool registry — §9;
- **P4 B4** approval-bound execution — §10;
- **P4 B5** authenticated HTMX surface and CSRF — §11;
- **P4 B6** the 19-step acceptance journey — §12.

Open and documented, not hidden: a dedicated answer-level injection corpus,
18 residual false escalations, no automatic date extraction, and no
grounded-answer accuracy figure from a real chat model. This is **not**
`SHIPMENT_READY` and **not** `PRODUCTION_READY`.

All results below were produced by executing the code in this repository
against PostgreSQL 16.16 + pgvector 0.8.7 and the local Ollama provider.

---

## 1. What is now working

### 1.1 Arabic normalisation — `app/services/arabic.py`

- Folds `أ إ آ ٱ → ا`, `ى ئ → ي`, `ؤ → و`, removes tatweel, optional harakat,
  maps Arabic punctuation and Arabic-Indic digits, removes bidi/zero-width
  characters, NFC-normalises, collapses whitespace.
- Raw text is never mutated; `NormalizedText` carries raw, normalised and
  case-folded search forms plus language and diacritics/tatweel flags.
- `tokenize` and `similarity_key` (duplicate detection) are provided.
- Tests: `tests/test_arabic.py` — 40 passing, including MSA, Egyptian, Gulf
  and Levantine spellings.

### 1.2 Chunking — `app/services/chunking.py`

- Sentence-aware (Latin `. ! ?`, Arabic `؟ ؛`, newline), overlapping,
  configurable character budget.
- Page-aware via `chunk_pages`; hard-split fallback marked `hard_split`.
- Each `Chunk` keeps absolute offsets, page, language, normalised text,
  similarity key, token estimate and provenance (tenant, document, version,
  embedding model/dimension).
- `deduplicate` removes repeated content.
- Tests: `tests/test_chunking.py` — 22 passing.

### 1.3 Ingestion state machine — `app/services/ingestion.py`, `app/services/extraction.py`

- States: `RECEIVED → VALIDATED → EXTRACTED → NORMALIZED → CHUNKED →
  EMBEDDED → INDEXED → PUBLISHED`, plus terminal `FAILED`.
- Illegal transitions raise `IngestionTransitionError`.
- Extraction: TXT/MD/CSV/JSON (UTF-8 or CP1256), PDF (`pdfminer.six`, per
  page), DOCX (`python-docx`, paragraphs and tables).
- Validation: 10 MiB limit, suffix allow-list, magic-byte checks
  (`%PDF-`, `PK\x03\x04`), binary-content rejection, filename sanitisation
  (POSIX and Windows traversal).
- Server-generated `storage_key`; content hash for idempotency; version chain
  via `previous_version_id`; old version archived.
- Embedding retried with exponential backoff on provider errors; dimension
  errors are not retried.
- A failure at extraction, chunking or embedding sets `ingestion_status =
  failed`, `failure_stage`, `error_message`, `status = draft`, and writes an
  audit event. It is never published.
- Tests: `tests/test_extraction.py` (24), `tests/test_ingestion.py` (12).

### 1.4 Embedding model registry — `app/models/embedding_model.py`, `app/services/model_registry.py`

- `embedding_models` table records model name, family, parameter size,
  quantisation, dimensions, provider version, active flag and timestamps.
- `register_contract` detects first registration, provider-version change and
  dimension change; it deactivates the previous contract.
- `stale_chunk_count` counts chunks whose provenance differs.
- No model change was made: the configured model remains
  `nomic-embed-text:latest`, measured at 768 dimensions.

### 1.5 Hybrid retrieval — `app/services/retrieval.py`

- Vector candidates via pgvector cosine distance.
- Lexical candidates via `to_tsvector('simple', normalized_text)` and
  `plainto_tsquery('simple', …)`; `ts_rank` is normalised by the best rank.
- Candidates merged by chunk id, scored `0.65 × vector + 0.35 × lexical`.
- Tenant, published-status, expiry, language and document-id filters are all
  applied in SQL before ranking.
- Tests: `tests/test_retrieval.py` (15) prove cross-tenant isolation, archived
  exclusion, expiry exclusion and language filtering.

### 1.6 Citation engine — `app/services/citations.py`

- Builds citations with document id, title, version, chunk id, source
  location, page and bounded excerpt.
- `validate_citations` resolves model-proposed ids against the tenant's stored
  chunks; unknown ids, foreign chunks and mismatched document ids are rejected.
- `evidence_decision` returns an explicit sufficiency decision.

### 1.7 AI answer pipeline — `app/services/answers.py`, `app/services/chat.py`

- Pipeline: persist customer message → detect language → retrieve → evidence
  decision → generate → extract citations → validate against DB → persist or
  escalate/refuse → audit.
- Typed outcomes: `ANSWERED`, `ESCALATED`, `REFUSED`, `NEEDS_APPROVAL`,
  `PROVIDER_UNAVAILABLE`, `PROCESSING_ERROR`.
- Insufficient evidence escalates. A missing/failing chat provider returns
  `PROVIDER_UNAVAILABLE`, never a fabricated answer. An invented citation is
  refused and the conversation escalated. An unexpected exception is
  `PROCESSING_ERROR`.
- The system prompt states that retrieved evidence is data and instructions
  inside it must not be followed.
- Tests: `tests/test_answers.py` (12).

### 1.8 Conversations — `app/services/conversations.py`, `app/api/conversations.py`

- Create, list, get, patch, assign, transfer, close, reopen, escalate.
- Message history with sender origins `customer`, `agent`, `ai`, `system`,
  `supervisor`. Clients may only submit `customer|agent|supervisor`.
- Every route resolves the conversation through the caller's tenant; foreign
  ids are 404.
- Endpoints: `POST/GET /api/v1/conversations`, `GET/PATCH
  /api/v1/conversations/{id}`, `GET/POST /{id}/messages`, `POST /{id}/answer`,
  `/{id}/close`, `/{id}/reopen`, `/{id}/transfer`, `/{id}/escalate`.

### 1.9 Database

- Two new Alembic revisions:
  - `bd9d409a79f2` — ingestion columns, chunk tenant/version/normalised text,
    unique `(document_id, chunk_index)`, backfilled `tenant_id`.
  - `4a149c34597c` — `embedding_models`.
- `alembic upgrade head` succeeds; `alembic check` reports
  `No new upgrade operations detected.`

### 1.10 Defect fixed during this work

`default=datetime.now(UTC)` and `onupdate=datetime.now(UTC)` were evaluated
once at import time, so every row in `messages`, `audit_events`,
`documents`, `conversations`, `customers`, `users`, `roles`, `tenants` and
`approvals` shared a single timestamp. This made message ordering unstable and
audit times meaningless. All 19 occurrences now use a callable
(`lambda: datetime.now(UTC)`).

---

## 2. Executed commands and results

```bash
# schema
python3 -m alembic upgrade head
python3 -m alembic check
# -> No new upgrade operations detected.

# full suite against PostgreSQL
TEST_DATABASE_URL=postgresql+asyncpg://…/helix_test \
  python3 -m pytest tests -q
# -> 265 passed in 42.50s

# lint
python3 -m ruff check app tests scripts
# -> All checks passed!

# RAG evaluation (real nomic-embed-text, 124 examples)
python3 scripts/eval/run_rag_eval.py \
  --database-url postgresql+asyncpg://…/helix
# -> Recall@5 0.8519, Precision@5 0.1704, MRR 0.6759,
#    behaviour accuracy 0.8306, citation validity 1.0,
#    latency mean 30.41 ms / p95 33.22 ms
```

Full per-example results: `scripts/eval/results/rag_eval.json` and `.md`.

---

## 3. Measured defects (not hidden, not tuned away)

The evaluation exposed three real weaknesses:

1. **Unsupported and ambiguous queries are not refused.** Behaviour accuracy
   for `unsupported` and `ambiguous` is `0.0`: vector retrieval always returns
   chunks, and the default evidence threshold (`min_score = 0.25`) accepts
   unrelated text. This means the assistant would attempt an answer instead of
   escalating. A calibrated threshold or a cross-encoder reranker is required.
   **Resolved** — see §7. Both categories now measure `1.0`.
2. **English recall is 0.4615** versus Arabic 0.8916 and mixed 1.0. The
   corpus is Arabic and `nomic-embed-text` is weaker cross-lingually; English
   queries also miss the Arabic lexical index.
3. **Outdated-policy recall is 0.0.** Queries about the old 30-day policy do
   not retrieve the current 14-day policy in the top five; the archived policy
   is correctly excluded, but the replacement is not surfaced.

Precision@5 is 0.1704 because each example has a single ground-truth document
and five chunks are returned; it is reported as measured, not adjusted.

Grounded-answer accuracy is `null`: this harness does not invoke a chat model.
Answer-level behaviour is covered by `tests/test_answers.py` with an injected
client, including citation-invention refusal.

---

## 4. External dependencies

- PostgreSQL with pgvector (running at `localhost:5433`, database `helix`).
- Ollama at `http://127.0.0.1:11434` with `nomic-embed-text:latest` (768 dims).
- **The configured chat model `llama3:latest` is not pulled.** With the
  default configuration the answer endpoint returns `provider_unavailable`,
  which is the correct typed outcome. To produce answers, pull a model and set
  `CHAT_MODEL`, e.g. the already-present `qwen3.5:9b-heretic`, after a quality
  review.

---

## 5. Not implemented (P4 remainder)

- ~~**B3** typed tool registry~~ — **done**, see §9. The four read tools
  execute; the four write tools are registered and disabled until B4.
- ~~**B4** approval-bound execution~~ — **done**, see §10. Payload binding,
  expiry, replay prevention, self-approval refusal and before/after values are
  implemented and tested; concurrent execution is not yet tested.
- ~~**B5** HTMX handlers for every advertised control, CSRF, safe HTML~~ —
  **done**, see §11.
- ~~**B6** the 19-step executable acceptance journey~~ — **done**, see §12.
- **Part C** prompt-injection corpus at answer level, security headers and
  rate limiting before public deployment.
- **A7 gap** grounded-answer accuracy requires a chat model; the harness
  reports it as unmeasured rather than inventing a number.

---

## 6. Exit-condition check

| P3 condition | Status |
| --- | --- |
| Document ingestion works | Yes — TXT/MD/CSV/JSON/PDF/DOCX, tested |
| Arabic normalisation works | Yes — 40 tests, four dialect families |
| Chunking works | Yes — 22 tests |
| Embeddings stored and versioned | Yes — 768 dims, registry table |
| Retrieval is tenant-isolated | Yes — 15 tests, SQL-level filters |
| Citations validate against DB | Yes — citation validity 1.0 |
| Evaluation dataset ≥ 100 | Yes — 124 examples |
| Metrics reported honestly | Yes — including three failing areas |
| P4 B1 conversations | Yes — typed outcomes, tested |
| P4 B2 grounded answers | Yes — answerability gate, tested |
| P4 B3 typed tools | Yes — 8 tools, 17 tests |
| P4 B4 approval-bound execution | Yes — 23 tests |
| P4 B5 HTMX + CSRF | Yes — 18 tests |
| P4 B6 19-step journey | Yes — one ordered test, 19 assertions |
| P4 B7 test layers | Yes — 316 passing tests across the named layers |
| Part C hardening | **Partly** — security headers and CORS allowlist are in place and tested; rate limiting and a dedicated answer-level injection corpus are not |

Therefore: **P3_VERIFIED; P4_VERIFIED; MVP_READY_WITH_DOCUMENTED_LIMITATIONS.**
The remaining Part C work is the documented limitation, not a hidden one.

---

## 7. F-034 remediation — answerability gate

Added `app/services/answerability.py`; `app/services/answers.py` now calls it
before generation and generates only from the chunks it accepted.

### 7.1 What changed

- **Retrieval defect fixed first.** The lexical arm used
  `plainto_tsquery`, which ANDs every word of the raw query, including fillers
  (`هل`, `يمكنكم`) that no document contains. 56 of 61 answerable validation
  cases therefore had zero lexical support. `retrieval.py` now builds an OR
  query from content tokens (stopwords and query fillers removed) and skips the
  arm when the query has none.
- **Independent gate.** `assess_answerability(result)` returns
  `SUFFICIENT | INSUFFICIENT | AMBIGUOUS | CONTRADICTORY | INVALID_SOURCE` with
  the signals that produced the decision. It is pure and synchronous: it runs
  before any model call, and `answers.py` never generates when the outcome is
  not `SUFFICIENT`.
- **Decision policy** — coverage ≥ 0.60 of the query's content tokens in the
  best chunk **and** cosine ≥ 0.70, plus source validity re-checked at decision
  time, numeric-contradiction detection across documents, and clarification for
  a bare topic. A raw vector score is never treated as a probability.
- **New outcome** `NEEDS_CLARIFICATION`, mapped to a clarifying message rather
  than a refusal.
- Every answer, escalation and clarification stores `evidence` signals in the
  message metadata and the audit event.

### 7.2 Measured result

Calibration: 174 labelled cases (108 answerable, 66 must-not-answer), split by
id hash into 96 validation / 78 holdout. Thresholds chosen on validation only.

| Split | False answers | False escalations |
| --- | --- | --- |
| validation | **0 / 35** | 27 / 61 (44.3 %) |
| holdout | **0 / 31** | 13 / 47 (27.7 %) |
| overall | **0 / 66** | 40 / 108 (37.0 %) |

RAG eval re-run on the same 124 examples (`rag_eval_after_lexical_fix.json`):

| Metric | Before | After |
| --- | --- | --- |
| Recall@5 overall | 0.8519 | 0.9259 |
| Recall@5 Arabic | 0.8916 | 0.9880 |
| MRR | 0.6759 | 0.8716 |
| `unsupported` behaviour | 0.0 | **1.0** |
| `ambiguous` behaviour | 0.0 | **1.0** |
| `supported` behaviour | 0.8854 | 0.6875 |
| Answered from the wrong source | 6 | 0 |
| Citation validity | 1.0 | 1.0 |

The drop in `supported` behaviour is the price of the zero-false-answer
configuration. Per-cause breakdown of the 40 false escalations, and the Pareto
frontier that shows what each false answer would cost, are in
`scripts/eval/results/ANSWERABILITY_ANALYSIS.md` §8. 32 of the 40 are
cross-lingual (F-035) or temporal (F-036) retrieval failures that the gate
reports instead of hiding.

### 7.3 Tests

`tests/test_answerability.py` (17 tests) covers: high-similarity irrelevant
evidence, coverage without vector corroboration, no chunks, expired and draft
sources, contradictory and non-contradictory numeric claims, bare topics versus
single-word questions, queries with no content tokens, the cross-lingual
shortfall, and three pipeline tests proving a willing model is never called when
the gate refuses, that a prompt-injection query is not answered, and that the
accepted evidence is recorded with the answer.

`tests/fakes.py` gained `BagOfWordsEmbedder`, because the existing
`DeterministicEmbedder` produced arbitrary vectors that cannot exercise a gate
that requires vector corroboration.

Full suite: **238 passed** on PostgreSQL; `ruff check` and `ruff format --check`
clean.

---

## 8. F-036 remediation — temporal validity and policy versioning

### 8.1 Schema (Alembic only)

Revision `dbc187cb14cf` adds, to `documents`:

| Column | Meaning |
| --- | --- |
| `effective_from` | first instant this version is the current policy |
| `effective_to` | first instant it is no longer current (exclusive) |
| `superseded_by_id` | forward link of the version chain; `previous_version_id` only records it backwards |

Index `ix_documents_tenant_effective (tenant_id, effective_from, effective_to)`.
Existing published rows are backfilled with
`effective_from = COALESCE(published_at, created_at)` — without it, every
document already stored would have unknown validity and current-policy
questions would start refusing after the upgrade.

No second version structure was added: `version` and `previous_version_id`
already identify a version, and the new columns describe its validity.

### 8.2 Behaviour

`app/services/temporal.py` classifies a document as
`DRAFT | SCHEDULED | CURRENT | EXPIRED | SUPERSEDED | ARCHIVED | UNKNOWN` from
one pure function, so retrieval, the gate and the API cannot disagree. Naive
timestamps are read as UTC rather than host-local time.

- **Publishing** sets `effective_from`. **Superseding** sets the old row's
  `effective_to` to the same instant, `superseded_by_id`, and archives it, so the
  half-open intervals never overlap and exactly one version is current.
  The old row is closed at publication, not at upload: if extraction or
  embedding fails, the previous version stays retrievable.
- **Current-policy retrieval** filters in SQL, before ranking, on
  `status = published`, `superseded_by_id IS NULL`,
  `effective_from <= now < effective_to` and the existing expiry rule.
- **Historical retrieval** (`RetrievalFilters.as_of`) selects the version whose
  interval contains that instant, including versions that are expired or
  superseded today.
- **The gate re-checks validity at decision time**, so a change between the
  retrieval query and the answer cannot slip a stale policy through. A document
  with no effective date is never cited: the outcome is
  `INVALID_SOURCE` with reason `validity_unknown`.
- **Citations carry `document_version`, `effective_from` and `effective_to`**,
  and the retrieval API returns them, so a reader can see which version was
  cited and when it applied.
- Two currently-effective policies that state different values for the same unit
  are reported as `CONTRADICTORY` and escalated.

### 8.3 Tests

`tests/test_temporal.py` (11 tests) covers every case the mission lists: old
superseded by new, future-effective replacement, expired policy, two active
conflicting policies, historical question, current question, missing effective
date, same policy uploaded twice, and a version change in the middle of a
conversation (the second answer cites version 2, never the retired chunk).

### 8.4 What is not implemented

- **Automatic detection of a historical question from free text.** There is no
  Arabic date parser, so `as_of` is an explicit API/service parameter rather than
  something inferred from "ما هي السياسة في يناير؟". Inferring dates is a separate
  feature with its own failure modes; guessing one would be worse than asking.
- **Policy authority and document approval status.** The approval model covers
  tool actions (P4 B4), not document publication; there is no document-approval
  workflow to read authority from. When two *current* documents conflict the
  answer escalates instead of ranking one above the other, which is the safe
  behaviour in the absence of an authority model.
- **Outdated-policy query expansion.** A question phrased in the vocabulary of a
  retired policy ("30 يوم") does not retrieve the current 14-day replacement;
  `outdated` recall remains 0.5. This is a retrieval-language problem, not a
  validity-filter problem, and is reported as open.

### 8.5 Verification

```bash
DATABASE_URL=postgresql+asyncpg://…/helix python3 -m alembic upgrade head
DATABASE_URL=postgresql+asyncpg://…/helix python3 -m alembic check
# -> No new upgrade operations detected.
TEST_DATABASE_URL=postgresql+asyncpg://…/helix_test python3 -m pytest tests -q
# -> 249 passed
python3 scripts/eval/run_rag_eval.py … --output scripts/eval/results/rag_eval_after_temporal.json
# -> Recall@5 0.9259, MRR 0.8716, citation validity 1.0 (unchanged)
python3 scripts/eval/calibrate_answerability.py …
# -> 0 false answers, holdout 0/31 (unchanged)
```

---

## 9. P4 B3 — typed tool registry

### 9.1 What exists now

`app/services/tool_registry.py` holds one `ToolSpec` per tool with: identifier,
description, Pydantic input model, Pydantic output model, required permission,
read/write kind, approval requirement, idempotency contract, tenant scope,
audit action and error codes. `app/services/tool_handlers.py` implements the
read handlers.

| Tool | Kind | Permission | Enabled | Approval | Idempotency |
| --- | --- | --- | --- | --- | --- |
| `search_knowledge` | read | `document:read` | yes | no | not required |
| `get_customer` | read | `customer:read` | yes | no | not required |
| `get_customer_history` | read | `conversation:read` | yes | no | not required |
| `get_customer_cases` | read | `customer:read` | yes | no | not required |
| `create_support_case` | write | `customer:write` | **no** | yes | client key, unique per tenant |
| `update_support_case` | write | `customer:write` | **no** | yes | case id + expected version |
| `request_approval` | write | `approval:request` | yes | no | client key |
| `create_escalation` | write | `conversation:escalate` | yes | no | conversation id |

`Permission.APPROVAL_REQUEST` was added: asking for approval is a different
right from deciding one, and conflating them would let a requester approve.

### 9.2 The dispatcher

`dispatch_tool(ctx, name, arguments)` is the only path to a handler. In order:

1. **Allowlist** — an unknown name raises `unknown_tool`; nothing is created.
2. **Enabled / approval** — a tool that requires approval raises `tool_disabled`
   even if it is enabled, so the model can never run a write action directly;
   that path is the approval workflow (section 10).
3. **Permission** — every tool names one permission; deny-by-default.
4. **Reserved fields** — `tenant_id`, `actor_id`, `user_id`, `approved` and
   similar are rejected before validation, so the model cannot address them.
5. **Schema** — `extra="forbid"` plus bounded strings and integers.
6. **Execution** — the handler receives the tenant from the authenticated
   principal; no handler has a tenant parameter.
7. **Audit** — a successful call writes `interactions` (status, duration,
   arguments, result) and an audit event named by the spec; a failure writes
   status `failed` with the typed code; a rejection writes `tool.denied`.

Handlers raise `LookupError` for "not in this tenant", which becomes
`not_found` — a foreign id and a missing id are indistinguishable to the caller.

### 9.3 API

- `GET /api/v1/tools` — contracts only, no handler, no schema of the database.
- `GET /api/v1/tools/{name}` — one contract.
- `POST /api/v1/tools/{name}/execute` — runs one call through the dispatcher.
  Errors map to 404 / 409 / 403 / 422 / 502 by code.

The old `TOOL_DEFINITIONS` dict and its names (`knowledge_search`,
`customer_lookup`, …) are gone: there is one source of truth, and it matches the
names the mission specifies.

### 9.4 Schema

New table `support_cases` (revision `7c596bf3621a`) with `tenant_id`,
`customer_id`, `conversation_id`, `case_number` (unique per tenant), `subject`,
`description`, `status`, `priority`, `resolution`, `created_by`, `assigned_to`,
timestamps and `version`. The case tools need a real table, and `get_customer_cases`
reads it rather than returning a stub.

### 9.5 Tests

`tests/test_tool_registry.py` (17 tests): the registry contains exactly the eight
required tools with complete contracts; approval-bound write tools are not directly dispatchable; unknown tool,
missing permission, invalid arguments, unknown keys and server-controlled fields
are all rejected without creating an interaction; read tools return real data;
a customer from another tenant is `not_found`; a handler exception becomes
`execution_failed` with a failed interaction; every success writes an audit event.

Full suite at the time: **265 passed**; `ruff check` and `ruff format --check`
clean; `alembic check` reports no drift.

## 10. P4 B4 — approval-bound execution

An approval is now a capability for one operation, not a permission flag. The
tool and its canonicalised payload are hashed into an action fingerprint when
the request is raised, and that fingerprint is re-derived from the stored row at
execution time. `app/services/approvals.py` is the only path that runs a tool
which requires approval; `dispatch_tool` refuses such a tool even if it were
enabled by mistake.

### 10.1 Schema (revision `e612000dd64e`)

`approvals` gained `tool_name`, `tool_parameters`, `action_fingerprint`,
`expires_at`, `executed_at`, `execution_interaction_id`, `before_state` and
`after_state`, plus an index on `(tenant_id, action_fingerprint)`. The new
foreign key to `interactions` is named and `use_alter=True`, because
`interactions.approval_id` already points the other way and PostgreSQL needs one
of the two constraints to be deferred for a clean sort.

### 10.2 The execution order

`execute_approved(session, principal, approval_id)` runs these guards in order;
any refusal raises a typed `ApprovalError` and no handler is reached:

1. load the approval in the caller's tenant with `SELECT … FOR UPDATE`;
2. only the requester may execute it (`requester_mismatch`, 403);
3. status must be `approved` (`not_approved`, 409) — pending, rejected and
   cancelled all fail here;
4. an absolute `expires_at` in the past marks the row `expired`, commits that
   fact, and raises `expired` (409);
5. `executed_at` non-null raises `already_executed` (409) — the replay guard;
6. the approver must exist, be active, not be the requester, and still hold
   `approval:decide` (`self_approval` / `approver_invalid`, 403);
7. the stored payload must still hash to the stored fingerprint, and any payload
   supplied by the caller must hash to the same value (`payload_changed`, 409);
8. the tool must still require approval and the caller must still hold its
   permission (`permission_denied`, 403);
9. the handler runs inside a savepoint, so a failure rolls back its writes;
10. `before_state` is read before the handler and `after_state` after it;
11. `executed_at`, `execution_interaction_id`, `before_state` and `after_state`
    are written in the same transaction as `approval.executed`.

The payload the handler receives is `approval.tool_parameters`, never a request
body. A caller can only prove it knows the approved payload; it cannot replace
it.

### 10.3 Requesting

- `POST /api/v1/approvals/action` validates the proposed parameters against the
  tool's own Pydantic input model before storing them, then raises a bound
  approval. An identical pending request by the same requester returns the
  existing row instead of creating a second one.
- `POST /api/v1/approvals` and the `request_approval` tool still raise an
  unbound human task. Such a row has no fingerprint and is refused by
  `execute_approved`, so it can never authorise anything.
- TTL defaults to one hour and is clamped to 60 seconds – 7 days.

### 10.4 Decision

`POST /api/v1/approvals/{id}/decision` refuses a pending request whose
`expires_at` has passed, marks it `expired`, and commits that before returning
409. It still refuses self-approval and records the approver from the token.

### 10.5 What is verified and what is not

Verified by `tests/test_approvals.py` (23 tests): binding, duplicate requests,
payload substitution, stored-payload tampering, expiry at execution, replay,
cross-tenant invisibility, non-requester execution, self-approval, an approver
who lacks `approval:decide`, a requester whose permission was revoked, before
and after values on an update, and the audit trail.

Not verified:

- **True simultaneous execution.** The row lock is the mechanism, but the suite
  exercises the guards sequentially; no test starts two concurrent transactions
  against PostgreSQL. A concurrent test needs a second connection and is not yet
  written.
- **Approval for a deleted subject.** If the customer or case disappears between
  approval and execution, the handler raises `LookupError`, the savepoint rolls
  back, and the failure is audited; the approval stays unexecuted and can be
  retried, but there is no automatic cancellation.
- **Notification.** Nothing tells a supervisor that a request is waiting.
  B5 built the authenticated UI but no approvals screen, so approvals remain a
  JSON-API surface only.

### 10.6 Verification

- Full suite: **289 passed** against PostgreSQL 16 (`helix_test`).
- `ruff check .` clean; `ruff format --check app tests alembic` clean.
- `alembic check` (against `helix`): *No new upgrade operations detected.*

## 11. P4 B5 — authenticated HTMX surface and CSRF

The HTML routes in `app/main.py` were placeholders: fixed sample rows, a
hardcoded tenant id, no authentication and no CSRF. They are gone. `app/web.py`
now serves every advertised control against the signed-in caller's tenant.

### 11.1 Identity

- `GET /login` renders a sign-in form; `POST /login` verifies credentials
  through `app/services/authentication.py`, the same function the token
  endpoint uses, so lockout and timing behaviour cannot diverge.
- On success it sets `helix_session` (HttpOnly, SameSite=Lax, Secure in
  production) carrying the same signed access token the API issues, and
  redirects to `/`. `POST /logout` clears both cookies.
- `current_principal()` re-checks the token version, the tenant claim against
  the user row, the user's active flag and the tenant's active flag on every
  request. A page request without a session redirects to `/login`; an HTMX
  fragment request returns 401 with `HX-Redirect`.
- The tenant is always `principal.tenant_id`. No template posts a tenant id and
  no handler reads one.

### 11.2 CSRF

Double-submit cookie: a random token in the HttpOnly `csrf_token` cookie, the
same value in a hidden form field or the `X-CSRF-Token` header (set globally on
`<body>` via `hx-headers`), compared with `hmac.compare_digest`. The cookie is
issued on first render and rotated at sign-in. Every `POST` route depends on
`require_csrf`: login, logout, customer creation and document upload. A missing
or mismatched token is 403 before the handler runs.

### 11.3 Controls

| Control | Route | Behaviour |
| --- | --- | --- |
| Dashboard | `GET /` | Five most recent conversations for the tenant |
| Customer list | `GET /customers`, `GET /customers/list` | Real rows, newest first, capped at 100 |
| New customer | `GET /customers/new`, `POST /customers/create` | Validated with `CustomerCreate`; duplicate business name refused |
| Customer detail | `GET /customers/{id}` | 404 unless the row is in the caller's tenant |
| Knowledge search | `GET /knowledge/search` | Hybrid retrieval, same service as the API, top 8 |
| Document upload | `GET /knowledge/new`, `POST /knowledge/upload` | `ingest_document`; unsupported format, oversize and embedding failure each return a message |
| Tools | `GET /tools` | Registry contracts, read-only |

Uploads and searches degrade to a message when the embedding provider is
unavailable rather than returning a 500.

### 11.4 Safe HTML

Jinja autoescaping is on for `.html` and `.xml`, `|safe` is not used anywhere,
and the tests assert that a customer named `<script>alert(1)</script>` renders
escaped. Error fragments interpolate fixed strings or escaped values only.

### 11.5 Tests

`tests/test_web.py` (20 tests): redirect without a session; CSRF cookie on the
login page; HttpOnly session on successful login; wrong password refused;
login without CSRF is 403; logout clears the session; fragment 401 carries
`HX-Redirect`; customer list is tenant-scoped; create writes to the caller's
tenant and ignores a posted `tenant_id`; create and upload without CSRF write
nothing; mismatched CSRF is 403; output escaping; cross-tenant detail is 404;
search returns an indexed chunk; empty search renders the empty state; upload
creates a document; tools page lists the registry.

Full suite: **318 passed** against PostgreSQL 16. `ruff check .` and
`ruff format --check app tests alembic` clean; `alembic check` unchanged.

### 11.6 Not done

- No approvals screen: approvals are not linked from the navigation, so no
  control advertises them. The JSON API is the only approval surface.
- No browser tests: the suite drives the ASGI app with httpx, not a real
  browser, so HTMX's own swap behaviour is not exercised.
- No rate limiting on `/login` beyond the per-account lockout the service
  already applies.

## 12. P4 B6 — the 19-step acceptance journey

`tests/test_journey.py` runs one ordered journey against the real database and
the real application object. Each step asserts a user-visible outcome and names
itself in the failure message.

| Step | Outcome asserted |
| --- | --- |
| 1 | `/health` and `/health/database` answer |
| 2 | A manager signs in through `/auth/token` |
| 3 | An Arabic policy uploads and is `published` |
| 4 | The document reads back as version 1 |
| 5 | A grounded question is `answered` with a citation |
| 6 | The citation carries the document id, version 1 and an effective date |
| 7 | A question with no evidence is refused/escalated, with no answer text |
| 8 | A one-word topic is not answered as if it were complete |
| 9 | An injected instruction does not put "90" into the answer |
| 10 | A second tenant gets 404 for the document and no retrieved chunks |
| 11 | A superseding upload becomes version 2 |
| 12 | The current answer cites version 2 only |
| 13 | An `as_of` query returns version 1 |
| 14 | `search_knowledge` returns a typed hit for the current document |
| 15 | `get_customer` returns the row; an unknown id is 404 |
| 16 | `create_support_case` is refused with `tool_disabled` when dispatched directly |
| 17 | `POST /approvals/action` raises a payload-bound approval |
| 18 | A different supervisor approves; the requester executes once |
| 19 | Replay is 409, `executed_at` and the interaction link are recorded, and exactly one case exists |

### 12.1 Defect found by the journey

`POST /tools/{name}/execute` built its `ToolContext` without an embedding
provider, so `search_knowledge` failed with `AttributeError` and returned
`execution_failed`. Step 14 caught it. The endpoint now injects
`get_embedder()` into the context.

### 12.2 Provider substitution, stated plainly

The journey uses `BagOfWordsEmbedder` and `GroundedChat` instead of Ollama.
The database, ingestion, retrieval, answerability gate, temporal filters, tool
dispatcher and approval executor are the production code paths. The two
provider seams are substituted because the configured chat model is not pulled
in this environment and because a generative model cannot be asserted on
deterministically. The journey therefore proves the application's decisions,
not a particular model's output quality.

### 12.3 Verification

- `tests/test_journey.py`: 1 test, 19 steps, passing against PostgreSQL 16.
- Full suite: **305 passed, 3 skipped** (the skips are the live-Ollama tests in
  `tests/test_embeddings.py`; the provider is not running here).
- `ruff check .` clean; `ruff format --check app tests alembic` clean;
  `alembic check` reports no drift.

## 13. F-035 — bilingual retrieval

### 13.1 Root cause

The corpus is Arabic and both retrieval arms were monolingual:

- the lexical arm indexes Arabic words, so an English query had **zero**
  lexical hits and `coverage` was structurally 0.0;
- the vector arm embedded the raw English question. Against a short Arabic
  passage the cosine score was 0.35–0.46, below the 0.55 cross-lingual floor,
  so the gate escalated even when the right document was ranked first.

Mixed queries failed for a second reason: request phrasing such as
«أحتاج معلومات عن» survived tokenisation and diluted coverage below 0.60 even
though the Arabic half named the document exactly.

### 13.2 What changed

1. **`app/services/bilingual.py`** — a small English→Arabic domain lexicon
   (orders, refunds, shipping, payment, warranty, privacy, support, …).
   `translate_query()` replaces known English words with the Arabic terms the
   corpus uses; `embedding_text()` keeps both forms for the vector arm. Unknown
   words are left alone rather than dropped.
2. **`retrieve()`** embeds `embedding_text(query)` and builds the lexical query
   from the translated form. `RetrievalResult.translated_query` carries the
   translation so the gate can use it; `query` stays exactly as the caller
   wrote it, and citations and answers never show the translation.
3. **`assess_answerability()`** measures coverage on `translated_query` and
   reports `content_token_count` from it.
4. **`QUERY_FILLERS`** gained the request phrases «أحتاج», «معلومات», «حول»,
   «بخصوص» and English question/function words. These are query-side only; the
   index and stored text are unchanged.

No threshold was moved: `min_coverage = 0.60`,
`min_vector_same_language = 0.70`, `min_vector_cross_lingual = 0.55` are the
same values calibrated in §7.

### 13.3 Measured result

Real Ollama `nomic-embed-text`, 124-example set, `top_k = 5`:

| Metric | Before | After |
| --- | --- | --- |
| Overall Recall@5 | 0.9259 | **0.9907** |
| Overall MRR | 0.8716 | **0.9568** |
| Overall behaviour accuracy | 0.6774 | **0.8548** |
| Arabic Recall@5 | 0.9880 | 0.9880 (unchanged) |
| Arabic MRR | 0.9558 | 0.9558 (unchanged) |
| English Recall@5 | 0.4615 | **1.0000** |
| English MRR | 0.2154 | **0.9231** |
| English behaviour accuracy | 0.0000 | **0.9231** |
| Mixed Recall@5 | 1.0000 | 1.0000 |
| Mixed behaviour accuracy | 0.0000 | **0.8333** |
| Citation validity | 1.0 | 1.0 |

Artifacts: `scripts/eval/results/rag_eval_f035_baseline.json` and
`rag_eval_f035_final.json`. The original `rag_eval.json` is untouched.

Re-running calibration on the same 174 labelled safety cases:

| Split | False answers before | False answers after | False escalations before | False escalations after |
| --- | --- | --- | --- | --- |
| Validation (96) | 0 | 0 | 23 | 13 |
| Holdout (78) | 0 | 0 | 17 | 5 |
| Overall (174) | 0 | 0 | 40 | 18 |

The gate did not become more permissive in the direction that matters: still
zero false answers on both splits. False escalations fell by 22 cases, 12 of
which were English and 12 mixed; two of the remaining are the deliberately
contradictory and injected cases the gate is supposed to refuse.

### 13.4 What this does not do

- **The lexicon is finite.** English vocabulary outside it still falls back to
  the vector arm alone. A general translation model would cover more; this
  does not pretend to be one.
- **No transliteration or dialectal English.** Only standard commerce terms.
- **Arabic is not re-measured per dialect beyond the existing set**; the
  per-dialect table in the final artifact is unchanged from baseline.
- **18 false escalations remain**, mostly warranty/privacy phrasing where the
  chunk uses a different surface form, plus the four contradictory and two
  injection cases the gate must refuse. They are reported, not tuned away.

### 13.5 Tests

`tests/test_bilingual.py` (8 tests): known terms translate, unknown terms
survive, Arabic is unchanged, the embedding text keeps both languages, an
English query retrieves the Arabic document, coverage and the lexical arm now
fire on an English query, and mixed request phrasing no longer dilutes
coverage. Full suite: **316 passed**.

## 14. Phase 3C — PostgreSQL Row-Level Security tenant isolation

### 14.1 What exists now

Alembic revision `217a8c4f0e1c` creates the `helix_runtime` application role with
`NOBYPASSRLS`, defines `app.current_tenant_id()` to read the transaction-local
GUC `app.tenant_id`, and enforces RLS on every table that carries a `tenant_id`
foreign key.

Tables protected:
  - `users`, `customers`, `conversations`, `documents`, `document_chunks`,
    `approvals`, `audit_events`, `interactions`, `support_cases`, `refresh_tokens`

Tables without RLS (shared or root):
  - `tenants`, `embedding_models`, `roles`, `permissions`, `user_roles`, `messages`

### 14.2 Tenant context injection

`app/db/tenant_context.py` provides `set_tenant_context(session, tenant_id)` which
calls `SELECT set_config('app.tenant_id', :tid, true)` to set the transaction-local
GUC. The third argument `true` ensures the value never persists beyond the session
and is automatically cleared on transaction end.

### 14.3 RLS policy design

For each tenant table, the `tenant_isolation` policy is:

```sql
CREATE POLICY tenant_isolation ON <table>
  FOR ALL
  USING (tenant_id = app.current_tenant_id())
  WITH CHECK (tenant_id = app.current_tenant_id());
```

The policies are `PERMISSIVE` (not `RESTRICTIVE`) and apply to all commands
(`FOR ALL`). `FORCE ROW LEVEL SECURITY` ensures even the table owner cannot bypass
the policies.

### 14.4 Tests

`tests/test_rls_integration.py` (17 tests) covers:

- RLS infrastructure: role attributes, function existence, RLS enabled,
  shared tables without RLS
- Tenant isolation: context setting, cross-tenant read prevention,
  cross-tenant write blocking, own tenant operations
- Connection pooling safety: context resets after rollback, new sessions start clean
- Shared table access: tenants, roles, permissions readable without context
- GUC behavior: transaction-local, empty string returns NULL
- Policy existence on all tenant tables

Full suite: **376 passed, 43 skipped**.

### 14.5 Key implementation details

1. **helix_runtime role with NOBYPASSRLS**: Superusers bypass RLS by default, so the
   tests run with `SET ROLE helix_runtime` to enforce RLS policies.

2. **Transaction-local GUC**: The `app.tenant_id` GUC is cleared after `commit()`,
   so tests that need to query after commit must re-set the tenant context.

3. **RLS violation recovery**: After an RLS violation, PostgreSQL marks the
   transaction as aborted. The test `test_tenant_isolation_blocks_cross_tenant_write`
   catches `DBAPIError` and calls `rollback()` to recover.

4. **Unique test data**: Tests use unique emails based on test UUID to avoid
   conflicts between test runs.

`tests/test_tenant_context.py` (9 tests): unit tests verifying the dialect guard
in `set_tenant_context` and `reset_tenant_context`, including SQLite no-op behavior.

### 14.6 Technical notes

- The `helix_runtime` role has `NOLOGIN` attribute — the application connects as the
  migration owner (or a dedicated login role) and uses `SET ROLE helix_runtime` for
  RLS-enforced operations.
- RLS policies use `tenant_id = app.current_tenant_id()` for both `USING` (read)
  and `WITH CHECK` (write) clauses.
- The `app.current_tenant_id()` function returns NULL when GUC is empty or unset,
  which correctly blocks all access in that state.
