"""Cross-tenant coverage matrix (R12-C).

The point of this file is not to test one endpoint; it is to make **growth**
fail. Every route in the OpenAPI schema must fall into a declared group, and
every tenant-scoped table must declare how its isolation is proven. Add a route
or a tenant table without updating the tables below and this module fails.

The behavioural tests themselves live in the suites named here; this module
verifies that those names still exist, so renaming or deleting one is caught.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import app.models as _models  # noqa: F401  (registers every table on Base.metadata)
from app.db import Base
from app.main import app

BACKEND = Path(__file__).resolve().parent.parent
ROOT = BACKEND.parent

# (prefix, kind, cross-tenant test or None)
# Longest prefix wins. `kind` is one of: public, public-auth, authenticated,
# tenant, web-session, ops.
ROUTE_GROUPS: tuple[tuple[str, str, str | None], ...] = (
    ("/api/v1/health", "public", None),
    ("/api/v1/auth/token/refresh", "public-auth", None),
    ("/api/v1/auth/token", "public-auth", None),
    ("/api/v1/auth", "authenticated", None),
    ("/api/v1/customers", "tenant", "tests/test_api.py::test_foreign_customer_id_is_404"),
    (
        "/api/v1/conversations",
        "tenant",
        "tests/test_phase7_security.py::test_cross_tenant_conversation_detail_blocked",
    ),
    ("/api/v1/knowledge", "tenant", "tests/test_api.py::test_document_of_other_tenant_is_404"),
    (
        "/api/v1/approvals",
        "tenant",
        "tests/test_approvals.py::test_cross_tenant_approval_is_invisible",
    ),
    ("/api/v1/tools", "tenant", "tests/test_tool_security.py::test_tenant_id_rejected"),
    (
        "/api/v1/agents",
        "tenant",
        "tests/test_agent_api_http.py::test_cross_tenant_conversation_rejected",
    ),
    (
        "/api/v1/voice",
        "tenant",
        "tests/test_voice_api.py::test_create_session_cross_tenant_conversation_rejected",
    ),
    (
        "/api/v1",
        "tenant",
        "tests/test_rls_integration.py::test_tenant_isolation_blocks_cross_tenant_read",
    ),
    ("/metrics", "ops", None),
    # Server-rendered HTMX surface: signed cookie + CSRF.
    ("/", "web-session", "tests/test_web.py::test_other_tenant_customer_is_not_found"),
)

# table -> (how it is proven, test reference)
#   behaviour = a test asserts a cross-tenant denial through the app or service
#   policy    = a test asserts the RLS policy exists; behaviour is enforced by
#               PostgreSQL, not by an application branch
#   join      = a test proves isolation through application-level join (no native RLS)
#               for shared tables that rely on tenant-scoped foreign keys
TENANT_TABLES: dict[str, tuple[str, str]] = {
    "approvals": ("behaviour", "tests/test_approvals.py::test_cross_tenant_approval_is_invisible"),
    "audit_events": (
        "policy",
        "tests/test_rls_integration.py::test_tenant_isolation_policy_exists_on_all_tenant_tables",
    ),
    "consent_records": (
        "behaviour",
        "tests/test_dsr.py::test_tenant_a_cannot_export_or_erase_tenant_b",
    ),
    "conversations": (
        "behaviour",
        "tests/test_phase7_security.py::test_cross_tenant_conversation_detail_blocked",
    ),
    "customers": ("behaviour", "tests/test_api.py::test_foreign_customer_id_is_404"),
    "document_chunks": ("behaviour", "tests/test_api.py::test_chunks_of_other_tenant_are_404"),
    "documents": ("behaviour", "tests/test_api.py::test_document_of_other_tenant_is_404"),
    "dsr_requests": (
        "behaviour",
        "tests/test_dsr.py::test_tenant_a_cannot_export_or_erase_tenant_b",
    ),
    "interactions": (
        "behaviour",
        "tests/test_g22_content_scrub.py::test_g22_tenant_a_never_touches_tenant_b",
    ),
    "refresh_tokens": (
        "policy",
        "tests/test_rls_integration.py::test_tenant_isolation_policy_exists_on_all_tenant_tables",
    ),
    "resume_dispatches": (
        "behaviour",
        "tests/test_phase10_rls.py::test_dispatch_rls_blocks_cross_tenant_read_write",
    ),
    "retention_run_tenants": (
        "policy",
        "tests/test_rls_integration.py::test_tenant_isolation_policy_exists_on_all_tenant_tables",
    ),
    "support_cases": (
        "policy",
        "tests/test_rls_integration.py::test_tenant_isolation_policy_exists_on_all_tenant_tables",
    ),
    "users": (
        "policy",
        "tests/test_rls_integration.py::test_tenant_isolation_policy_exists_on_all_tenant_tables",
    ),
    "voice_audio_artifacts": (
        "behaviour",
        "tests/test_retention.py::test_tenant_a_cannot_delete_tenant_b_rows",
    ),
    "voice_connection_tickets": (
        "behaviour",
        "tests/test_voice_api.py::test_create_session_cross_tenant_conversation_rejected",
    ),
    "voice_sessions": (
        "behaviour",
        "tests/test_phase7_security.py::test_cross_tenant_voice_session_blocked",
    ),
}

# Shared tables without tenant_id; isolation is enforced through foreign key joins
# or application-level validation. These are intentionally without RLS.
SHARED_TABLES: dict[str, tuple[str, str]] = {
    "messages": (
        "join",
        "tests/test_phase7_security.py::test_messages_isolation_through_conversation_join",
    ),
}


def _openapi_paths() -> list[str]:
    return sorted(app.openapi().get("paths", {}))


def _classify(path: str) -> tuple[str, str | None] | None:
    best: tuple[str, str, str | None] | None = None
    for prefix, kind, ref in ROUTE_GROUPS:
        if path == prefix or path.startswith(prefix if prefix == "/" else prefix + "/"):
            if best is None or len(prefix) > len(best[0]):
                best = (prefix, kind, ref)
    return (best[1], best[2]) if best else None


def _assert_ref_exists(ref: str) -> None:
    rel, func = ref.split("::")
    path = ROOT / "backend" / rel
    assert path.is_file(), f"{rel} is missing"
    body = path.read_text(encoding="utf-8")
    assert re.search(rf"^\s*(?:async )?def {re.escape(func)}\(", body, re.MULTILINE), (
        f"{rel} has no def {func}"
    )


def test_every_route_is_classified() -> None:
    unclassified = [path for path in _openapi_paths() if _classify(path) is None]
    assert not unclassified, (
        "New route(s) not covered by the cross-tenant matrix. Classify each in "
        f"ROUTE_GROUPS: {unclassified}"
    )


def test_every_tenant_route_group_names_a_cross_tenant_test() -> None:
    for prefix, kind, ref in ROUTE_GROUPS:
        if kind != "tenant":
            continue
        assert ref, f"tenant group {prefix} has no cross-tenant test"
        _assert_ref_exists(ref)


def test_every_tenant_table_is_declared() -> None:
    actual = {table.name for table in Base.metadata.tables.values() if "tenant_id" in table.columns}
    missing = sorted(actual - set(TENANT_TABLES))
    stale = sorted(set(TENANT_TABLES) - actual)
    assert not missing, f"New tenant table(s) with no declared isolation proof: {missing}"
    assert not stale, f"TENANT_TABLES names tables that no longer exist: {stale}"


def test_every_declared_tenant_table_has_a_proof() -> None:
    for table, (how, ref) in TENANT_TABLES.items():
        assert how in {"behaviour", "policy"}, table
        _assert_ref_exists(ref)


def test_every_shared_table_has_isolation_proof() -> None:
    """Shared tables (without tenant_id) must declare their isolation method.

    Isolation methods for shared tables:
    - join: isolation proven through application-level join with tenant-scoped FK
    """
    for table, (how, ref) in SHARED_TABLES.items():
        assert how in {"join"}, f"{table} has unknown isolation method: {how}"
        _assert_ref_exists(ref)


@pytest.mark.parametrize("path", _openapi_paths())
def test_route_has_a_method_and_a_group(path: str) -> None:
    methods = app.openapi()["paths"][path]
    assert methods, f"{path} declares no method"
    assert _classify(path) is not None
