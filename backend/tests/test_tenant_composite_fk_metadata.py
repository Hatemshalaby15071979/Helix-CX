"""Metadata half of the R14-B/N18 composite-FK fix.

The live-PostgreSQL behaviour (cross-tenant parent rejected, B-parent and
nonexistent-parent errors identical) is proven in
``test_runtime_role_integration.py`` against the catalog. This file proves
the *models* carry the same composite FKs the migration installs, so a
``create_all`` database and a migrated database have the same edges. Runs
everywhere (no database needed): it inspects ``Base.metadata`` only.
"""

from sqlalchemy import ForeignKeyConstraint, UniqueConstraint

from app.db import Base

# (child_table, parent_column, parent_table) — every FK edge in
# r14bfk000001_r14b_tenant_composite_fks.py where child and parent both
# carry tenant_id. Keep in sync with that migration's _EDGES list.
EDGES = [
    ("approvals", "requester_id", "users"),
    ("approvals", "approver_id", "users"),
    ("approvals", "assigned_to_id", "users"),
    ("approvals", "execution_interaction_id", "interactions"),
    ("audit_events", "actor_id", "users"),
    ("audit_events", "conversation_id", "conversations"),
    ("conversations", "customer_id", "customers"),
    ("conversations", "agent_id", "users"),
    ("conversations", "transferred_to", "users"),
    ("documents", "created_by", "users"),
    ("documents", "previous_version_id", "documents"),
    ("documents", "superseded_by_id", "documents"),
    ("document_chunks", "document_id", "documents"),
    ("interactions", "agent_id", "users"),
    ("interactions", "approval_id", "approvals"),
    ("interactions", "conversation_id", "conversations"),
    ("support_cases", "customer_id", "customers"),
    ("support_cases", "conversation_id", "conversations"),
    ("support_cases", "created_by", "users"),
    ("support_cases", "assigned_to", "users"),
    ("refresh_tokens", "user_id", "users"),
    ("consent_records", "customer_id", "customers"),
    ("resume_dispatches", "approval_id", "approvals"),
    ("voice_sessions", "conversation_id", "conversations"),
    ("voice_sessions", "actor_id", "users"),
    ("voice_connection_tickets", "actor_id", "users"),
    ("voice_connection_tickets", "voice_session_id", "voice_sessions"),
    ("voice_connection_tickets", "conversation_id", "conversations"),
    ("voice_audio_artifacts", "session_id", "voice_sessions"),
]

PARENTS_NEEDING_UNIQUE = [
    "users",
    "customers",
    "documents",
    "approvals",
    "interactions",
    "voice_sessions",
    "conversations",  # pre-existing uq_conversations_tenant_id
]


def _fk_constraints(table_name: str) -> list[ForeignKeyConstraint]:
    table = Base.metadata.tables[table_name]
    return [c for c in table.constraints if isinstance(c, ForeignKeyConstraint)]


def test_every_tenant_edge_is_composite_in_metadata():
    missing = []
    for child, parent_col, parent in EDGES:
        found = False
        for constraint in _fk_constraints(child):
            local = [c.name for c in constraint.columns]
            remote = (
                [c.name for c in constraint.elements] if hasattr(constraint, "elements") else []
            )
            remote_cols = [e.target_fullname for e in constraint.elements]
            if local == ["tenant_id", parent_col] and remote_cols == [
                f"{parent}.tenant_id",
                f"{parent}.id",
            ]:
                found = True
                break
            _ = remote
        if not found:
            missing.append(f"{child}.{parent_col} -> {parent}")
    assert not missing, "model metadata is missing composite FKs:\n" + "\n".join(missing)


def test_parents_have_tenant_id_id_unique():
    missing = []
    for parent in PARENTS_NEEDING_UNIQUE:
        table = Base.metadata.tables[parent]
        ok = any(
            isinstance(c, UniqueConstraint)
            and [col.name for col in c.columns] == ["tenant_id", "id"]
            for c in table.constraints
        )
        if not ok:
            missing.append(parent)
    assert not missing, f"parents missing UNIQUE (tenant_id, id): {missing}"
