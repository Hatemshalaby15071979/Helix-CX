"""R13-A: database-level tenant isolation for messages and user_roles.

N9: ``messages`` carried no ``tenant_id`` and no RLS; ``helix_runtime`` could
read every tenant's messages with a direct SELECT. It is tenant-owned through
``conversations``, so it now gets a fail-closed policy that scopes through the
protected parent.

``user_roles`` is the same class of leak: it has no ``tenant_id`` and was left
without RLS "tenant enforced via users FK", but a direct SELECT returned every
tenant's role assignments. It is scoped through ``users``.

Both policies use ``USING`` and ``WITH CHECK`` and reference
``app.current_tenant_id()`` (the HMAC verifier). With no context, or a forged
token, the verifier returns NULL and the EXISTS subquery matches nothing, so
the table fails closed.

PostgreSQL-only; SQLite test databases skip it and rely on explicit predicates.

Revision ID: b7e4c1a9d2f5
Revises: 3a4b5c6d7e8f
Create Date: 2026-12-06
"""

from __future__ import annotations

from alembic import op

revision: str = "b7e4c1a9d2f5"
down_revision: str | None = "3a4b5c6d7e8f"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

# table -> (policy name, parent table, parent id column, child fk column)
_SCOPED = {
    "messages": ("tenant_isolation_messages", "conversations", "id", "conversation_id"),
    "user_roles": ("tenant_isolation_user_roles", "users", "id", "user_id"),
}


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgresql():
        return
    for table, (policy, parent, parent_id, child_fk) in _SCOPED.items():
        expr = (
            f"EXISTS (SELECT 1 FROM {parent} p "
            f"WHERE p.{parent_id} = {table}.{child_fk} "
            f"AND p.tenant_id = app.current_tenant_id())"
        )
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {table}")
        op.execute(f"CREATE POLICY {policy} ON {table} FOR ALL USING ({expr}) WITH CHECK ({expr})")


def downgrade() -> None:
    if not _is_postgresql():
        return
    for table, (policy, _parent, _pid, _fk) in _SCOPED.items():
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
