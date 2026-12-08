"""R14-B (N18): bind every tenant-carrying FK edge to its tenant.

R14 measured that, with the app connected directly as ``helix_runtime``, a
tenant-A row could reference tenant-B entities on 11 FK edges (and more in
the full audit): RLS policies check the child's own ``tenant_id`` column,
but single-column FKs only prove the parent *exists* — in anybody's tenant.

Fix: every FK edge where child and parent both carry ``tenant_id`` becomes a
composite FK ``(tenant_id, parent_id) REFERENCES parent(tenant_id, id)``,
backed by a new ``UNIQUE (tenant_id, id)`` on each parent (``conversations``
already had one). Existing rows are checked, not deleted: each new FK is
added ``NOT VALID`` and then ``VALIDATE``\\ d — on a database that already
contains cross-tenant references the validation fails loudly and the
migration rolls back for an operator to resolve explicitly.

Edges deliberately *not* converted:

* ``messages.conversation_id`` / ``messages.sender_id`` and
  ``user_roles.user_id`` / ``user_roles.assigned_by`` — the child has no
  ``tenant_id`` column; isolation is by parent-scoped RLS policy (tightened
  by the preceding grants revision to also check the sender/assigner).
* ``interactions.message_id`` — the parent (``messages``) has no
  ``tenant_id`` to composite against; the interactions policy checks the
  message's conversation tenant instead.
* Anything referencing ``tenants`` (the tenant id *is* the tenant),
  ``roles``/``permissions`` (global definitions) or ``retention_runs`
  (global operational rows): no tenant pair exists to bind.

PostgreSQL-only; SQLite test databases enforce the same composite FKs from
the models (``create_all``), without RLS.

Revision ID: c14b00000002
Revises: c14b00000001
Create Date: 2026-12-08
"""

from __future__ import annotations

from alembic import op

revision: str = "c14b00000002"
down_revision: str | None = "c14b00000001"
branch_labels: str | None = None
depends_on: str | None = None

RUNTIME_ROLE = "helix_runtime"

# Parents gaining UNIQUE (tenant_id, id). conversations already has
# uq_conversations_tenant_id, so it is not listed.
_NEW_UNIQUES: list[str] = ["users", "customers", "documents", "approvals", "interactions", "voice_sessions"]

# (child_table, old_fk_name, child_parent_column, parent_table, ondelete_sql)
# ondelete_sql is "" (NO ACTION, the previous behaviour), "ON DELETE CASCADE",
# or the column-scoped "ON DELETE SET NULL (session_id)" for artifacts.
_EDGES: list[tuple[str, str, str, str, str]] = [
    # -> users
    ("approvals", "approvals_requester_id_fkey", "requester_id", "users", ""),
    ("approvals", "approvals_approver_id_fkey", "approver_id", "users", ""),
    ("approvals", "approvals_assigned_to_id_fkey", "assigned_to_id", "users", ""),
    ("audit_events", "audit_events_actor_id_fkey", "actor_id", "users", ""),
    ("conversations", "conversations_agent_id_fkey", "agent_id", "users", ""),
    ("conversations", "conversations_transferred_to_fkey", "transferred_to", "users", ""),
    ("documents", "documents_created_by_fkey", "created_by", "users", ""),
    ("interactions", "interactions_agent_id_fkey", "agent_id", "users", ""),
    ("support_cases", "fk_support_cases_created_by_users", "created_by", "users", ""),
    ("support_cases", "fk_support_cases_assigned_to_users", "assigned_to", "users", ""),
    ("refresh_tokens", "refresh_tokens_user_id_fkey", "user_id", "users", "ON DELETE CASCADE"),
    ("voice_sessions", "voice_sessions_actor_id_fkey", "actor_id", "users", ""),
    ("voice_connection_tickets", "voice_connection_tickets_actor_id_fkey", "actor_id", "users", ""),
    # -> customers
    ("conversations", "conversations_customer_id_fkey", "customer_id", "customers", ""),
    ("support_cases", "fk_support_cases_customer_id_customers", "customer_id", "customers", ""),
    ("consent_records", "consent_records_customer_id_fkey", "customer_id", "customers", "ON DELETE CASCADE"),
    # -> conversations
    ("audit_events", "audit_events_conversation_id_fkey", "conversation_id", "conversations", ""),
    ("interactions", "interactions_conversation_id_fkey", "conversation_id", "conversations", ""),
    ("support_cases", "fk_support_cases_conversation_id_conversations", "conversation_id", "conversations", ""),
    ("voice_sessions", "voice_sessions_conversation_id_fkey", "conversation_id", "conversations", ""),
    ("voice_connection_tickets", "voice_connection_tickets_conversation_id_fkey", "conversation_id", "conversations", ""),
    # -> documents (incl. self-references)
    ("document_chunks", "document_chunks_document_id_fkey", "document_id", "documents", ""),
    ("documents", "fk_documents_previous_version_id_documents", "previous_version_id", "documents", ""),
    ("documents", "fk_documents_superseded_by_id_documents", "superseded_by_id", "documents", ""),
    # -> approvals
    ("interactions", "interactions_approval_id_fkey", "approval_id", "approvals", ""),
    ("resume_dispatches", "resume_dispatches_approval_id_fkey", "approval_id", "approvals", ""),
    # -> interactions
    ("approvals", "fk_approvals_execution_interaction_id_interactions", "execution_interaction_id", "interactions", ""),
    # -> voice_sessions
    ("voice_connection_tickets", "voice_connection_tickets_voice_session_id_fkey", "voice_session_id", "voice_sessions", ""),
    ("voice_audio_artifacts", "voice_audio_artifacts_session_id_fkey", "session_id", "voice_sessions", "ON DELETE SET NULL (session_id)"),
]


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _fk_name(child: str, parent_col: str) -> str:
    return f"fk_{child}_tenant_{parent_col}"


def _unique_name(table: str) -> str:
    return f"uq_{table}_tenant_id_id"


def upgrade() -> None:
    if not _is_postgresql():
        return
    for table in _NEW_UNIQUES:
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {_unique_name(table)} UNIQUE (tenant_id, id)")
    for child, old_name, parent_col, parent, ondelete in _EDGES:
        new_name = _fk_name(child, parent_col)
        suffix = f" {ondelete}" if ondelete else ""
        op.execute(f"ALTER TABLE {child} DROP CONSTRAINT {old_name}")
        op.execute(
            f"ALTER TABLE {child} ADD CONSTRAINT {new_name} "
            f"FOREIGN KEY (tenant_id, {parent_col}) REFERENCES {parent} (tenant_id, id){suffix} NOT VALID"
        )
        # Validates existing rows; raises (and rolls back) if any existing row
        # already points across tenants. Nothing is deleted silently.
        op.execute(f"ALTER TABLE {child} VALIDATE CONSTRAINT {new_name}")


def downgrade() -> None:
    if not _is_postgresql():
        return
    for child, old_name, parent_col, parent, ondelete in reversed(_EDGES):
        new_name = _fk_name(child, parent_col)
        suffix = f" {ondelete}" if ondelete else ""
        op.execute(f"ALTER TABLE {child} DROP CONSTRAINT {new_name}")
        op.execute(
            f"ALTER TABLE {child} ADD CONSTRAINT {old_name} "
            f"FOREIGN KEY ({parent_col}) REFERENCES {parent} (id){suffix}"
        )
    for table in reversed(_NEW_UNIQUES):
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {_unique_name(table)}")
