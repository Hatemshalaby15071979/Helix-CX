# mypy baseline (R9-B3)

Command: `cd backend && .venv311/bin/mypy app`. Before baseline: **197 errors in 35 files** (104 source files checked). After: `Success: no issues found in 104 source files`.

Mechanism: 35 `[[tool.mypy.overrides]]` entries in `backend/pyproject.toml`, 56 code suppressions, each scoped to one module and one error code. No `ignore_errors`, no global relaxation, no removal of a check. Every entry carries a reason comment in pyproject and a row below.

| Module | Code | Count | Reason |
| --- | --- | ---: | --- |
| `app.agents.checkpointer` | `arg-type` | 1 | dynamic SQLAlchemy/LLM payload values; validated at the boundary |
| `app.agents.checkpointer` | `no-untyped-def` | 16 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.agents.context` | `return-value` | 1 | dynamic LangGraph/provider payloads constrained by runtime schemas |
| `app.agents.graph` | `arg-type` | 3 | dynamic SQLAlchemy/LLM payload values; validated at the boundary |
| `app.agents.graph` | `attr-defined` | 7 | SQLAlchemy ResultRow / TypedDict dynamic attributes |
| `app.agents.graph` | `index` | 7 | LangGraph state is a union of dynamic dict shapes |
| `app.agents.graph` | `no-untyped-def` | 22 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.agents.graph` | `operator` | 1 | optional timestamp compared defensively; runtime guard present |
| `app.agents.multi_agent_graph` | `call-overload` | 1 | SQLAlchemy sessionmaker / Pregel overloads absent from stubs |
| `app.agents.multi_agent_graph` | `no-any-return` | 2 | untyped third-party result; validated at runtime |
| `app.agents.multi_agent_graph` | `no-untyped-def` | 9 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.agents.scheduler` | `no-untyped-def` | 2 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.agents.scheduler` | `union-attr` | 1 | optional connection/value guarded at runtime |
| `app.agents.specialists` | `arg-type` | 7 | dynamic SQLAlchemy/LLM payload values; validated at the boundary |
| `app.agents.specialists` | `call-arg` | 1 | legacy keyword passed to a Pydantic model; validated at runtime |
| `app.agents.state` | `override` | 1 | Pydantic BaseModel.model_copy signature differs in installed version |
| `app.agents.supervisor` | `arg-type` | 1 | dynamic SQLAlchemy/LLM payload values; validated at the boundary |
| `app.agents.supervisor` | `no-untyped-def` | 1 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.agents.tool_adapters` | `no-untyped-def` | 7 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.agents.tool_adapters` | `return-value` | 14 | dynamic LangGraph/provider payloads constrained by runtime schemas |
| `app.api.agents` | `arg-type` | 2 | dynamic SQLAlchemy/LLM payload values; validated at the boundary |
| `app.api.approvals` | `operator` | 1 | optional timestamp compared defensively; runtime guard present |
| `app.api.conversations` | `no-untyped-def` | 2 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.api.knowledge` | `misc` | 1 | dynamic typing of optional integrations |
| `app.api.tools` | `no-untyped-def` | 1 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.api.voice` | `misc` | 1 | dynamic typing of optional integrations |
| `app.api.voice` | `no-untyped-def` | 5 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.core.deps` | `no-untyped-def` | 2 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.db` | `call-overload` | 1 | SQLAlchemy sessionmaker / Pregel overloads absent from stubs |
| `app.db` | `misc` | 1 | dynamic typing of optional integrations |
| `app.main` | `no-untyped-def` | 6 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.observability.tracing` | `import-not-found` | 1 | optional OTLP gRPC exporter absent; import guarded by configure_tracing try/except |
| `app.observability.tracing` | `no-untyped-def` | 3 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.services.agent_resume` | `no-any-return` | 1 | untyped third-party result; validated at runtime |
| `app.services.answers` | `no-untyped-def` | 1 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.services.approvals` | `no-any-return` | 1 | untyped third-party result; validated at runtime |
| `app.services.approvals` | `operator` | 1 | optional timestamp compared defensively; runtime guard present |
| `app.services.approvals` | `union-attr` | 1 | optional connection/value guarded at runtime |
| `app.services.arabic` | `no-untyped-def` | 1 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.services.authentication` | `arg-type` | 2 | dynamic SQLAlchemy/LLM payload values; validated at the boundary |
| `app.services.authentication` | `attr-defined` | 2 | SQLAlchemy ResultRow / TypedDict dynamic attributes |
| `app.services.chat` | `no-untyped-def` | 1 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.services.embeddings` | `no-untyped-def` | 3 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.services.resume_dispatcher` | `no-untyped-def` | 8 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.services.resume_dispatcher` | `return-value` | 1 | dynamic LangGraph/provider payloads constrained by runtime schemas |
| `app.services.retention` | `attr-defined` | 3 | SQLAlchemy ResultRow / TypedDict dynamic attributes |
| `app.services.retention` | `index` | 1 | LangGraph state is a union of dynamic dict shapes |
| `app.services.retrieval` | `assignment` | 1 | exception subclasses share a variable in a legacy handler |
| `app.services.retrieval` | `no-untyped-def` | 3 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.services.retrieval` | `var-annotated` | 1 | SQLAlchemy Row list comprehension; annotation deferred |
| `app.services.temporal` | `no-untyped-def` | 1 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.services.tool_handlers` | `no-untyped-def` | 9 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.services.tool_registry` | `assignment` | 3 | exception subclasses share a variable in a legacy handler |
| `app.voice.providers` | `no-untyped-def` | 3 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.web` | `no-untyped-def` | 3 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |
| `app.web_enterprise` | `no-untyped-def` | 14 | legacy callbacks/FastAPI deps; annotations deferred, runtime behaviour covered by pytest |

By code: arg-type=6, assignment=2, attr-defined=3, call-arg=1, call-overload=2, import-not-found=1, index=2, misc=3, no-any-return=3, no-untyped-def=23, operator=3, override=1, return-value=3, union-attr=2, var-annotated=1

Baseline policy: these entries may only shrink. New modules/codes must be fixed, not added to this baseline, without an explicit owner decision.
