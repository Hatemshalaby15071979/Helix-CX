"""R14-B (N19): grant the runtime role exactly the writes the app performs.

R14 measured that, with the app connected directly as ``helix_runtime``:

* ``messages`` and ``user_roles`` were SELECT-only, so legitimate own-tenant
  writes failed by privilege — posting a message returned HTTP 500
  (``permission denied for table messages``);
* ``consent_records``, ``dsr_requests``, ``voice_sessions`` and
  ``voice_connection_tickets`` had **no grants at all**, although the app
  writes them (DSR operator flows in ``app/services/dsr.py``, voice session
  lifecycle in ``app/voice/``, retention purges in
  ``app/services/retention.py``);
* ``embedding_models`` was SELECT-only, although ``model_registry`` inserts
  and updates registry rows.

This revision grants exactly those privileges — no more. Tables the app never
writes keep their current grants and are the read-only allow-list carried in
``backend/tests/test_runtime_role_integration.py`` (each with a written
reason): ``tenants`` (provisioned by operators; app reads only),
``roles``/``permissions`` (global definitions; the permission *matrix* lives
in code), ``permission_roles`` (no app reads or writes), ``alembic_version``
and ``checkpoint_migrations`` (migration/DDL only).

Policies strengthened in the same revision (all still fail closed when
``app.current_tenant_id()`` is NULL):

* ``messages``: the existing conversation-scoped policy gains a sender check
  — ``sender_id`` must be NULL or a user of the caller's tenant.
* ``user_roles``: gains an ``assigned_by`` check — NULL or a user of the
  caller's tenant.
* ``interactions``: gains a message check — ``message_id`` must be NULL or a
  message whose conversation belongs to the caller's tenant. (The
  conversation FK itself is tenant-bound by the composite-FK revision that
  follows this one.)

PostgreSQL-only; SQLite test databases skip it and rely on explicit predicates.

Revision ID: c14b00000001
Revises: b7e4c1a9d2f5
Create Date: 2026-12-08
"""

from __future__ import annotations

from alembic import op

revision: str = "c14b00000001"
down_revision: str | None = "b7e4c1a9d2f5"
branch_labels: str | None = None
depends_on: str | None = None

RUNTIME_ROLE = "helix_runtime"

# table -> privileges granted in upgrade (revoked in downgrade).
# SELECT is listed where the table previously had no grants at all; where
# SELECT already existed it is harmless to restate via GRANT.
_GRANTS: dict[str, str] = {
    # add_message / answers / voice inserts; transcription updates; retention deletes.
    "messages": "SELECT, INSERT, UPDATE, DELETE",
    # role assignment rows (app/admin tooling writes UserRole).
    "user_roles": "SELECT, INSERT, UPDATE, DELETE",
    # dsr.set_consent inserts/updates; erase cascades from customers use the
    # FK cascade (owner-executed), so no DELETE grant is needed or given.
    "consent_records": "SELECT, INSERT, UPDATE",
    # DSR ledger: the app only inserts completed-request rows and reads them back.
    "dsr_requests": "SELECT, INSERT",
    # voice session create + state transitions + retention purge deletes.
    "voice_sessions": "SELECT, INSERT, UPDATE, DELETE",
    # ticket mint + consume/revoke updates + retention purge deletes.
    "voice_connection_tickets": "SELECT, INSERT, UPDATE, DELETE",
    # model_registry registers/updates embedding contracts; never deletes.
    "embedding_models": "INSERT, UPDATE",
}

_MESSAGES_EXPR = (
    "EXISTS (SELECT 1 FROM conversations p "
    "WHERE p.id = messages.conversation_id "
    "AND p.tenant_id = app.current_tenant_id()) "
    "AND (messages.sender_id IS NULL OR EXISTS (SELECT 1 FROM users u "
    "WHERE u.id = messages.sender_id "
    "AND u.tenant_id = app.current_tenant_id()))"
)
_MESSAGES_EXPR_ORIGINAL = (
    "EXISTS (SELECT 1 FROM conversations p "
    "WHERE p.id = messages.conversation_id "
    "AND p.tenant_id = app.current_tenant_id())"
)
_USER_ROLES_EXPR = (
    "EXISTS (SELECT 1 FROM users p "
    "WHERE p.id = user_roles.user_id "
    "AND p.tenant_id = app.current_tenant_id()) "
    "AND (user_roles.assigned_by IS NULL OR EXISTS (SELECT 1 FROM users a "
    "WHERE a.id = user_roles.assigned_by "
    "AND a.tenant_id = app.current_tenant_id()))"
)
_USER_ROLES_EXPR_ORIGINAL = (
    "EXISTS (SELECT 1 FROM users p "
    "WHERE p.id = user_roles.user_id "
    "AND p.tenant_id = app.current_tenant_id())"
)
_INTERACTIONS_EXPR = (
    "(tenant_id = app.current_tenant_id()) "
    "AND (message_id IS NULL OR EXISTS (SELECT 1 FROM messages m "
    "JOIN conversations c ON c.id = m.conversation_id "
    "WHERE m.id = interactions.message_id "
    "AND c.tenant_id = app.current_tenant_id()))"
)
_INTERACTIONS_EXPR_ORIGINAL = "(tenant_id = app.current_tenant_id())"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _replace_policy(table: str, policy: str, expr: str) -> None:
    op.execute(f"DROP POLICY IF EXISTS {policy} ON {table}")
    op.execute(f"CREATE POLICY {policy} ON {table} FOR ALL USING ({expr}) WITH CHECK ({expr})")


def upgrade() -> None:
    if not _is_postgresql():
        return
    for table, privs in _GRANTS.items():
        op.execute(f"GRANT {privs} ON {table} TO {RUNTIME_ROLE}")
    _replace_policy("messages", "tenant_isolation_messages", _MESSAGES_EXPR)
    _replace_policy("user_roles", "tenant_isolation_user_roles", _USER_ROLES_EXPR)
    _replace_policy("interactions", "tenant_isolation", _INTERACTIONS_EXPR)


def downgrade() -> None:
    if not _is_postgresql():
        return
    _replace_policy("messages", "tenant_isolation_messages", _MESSAGES_EXPR_ORIGINAL)
    _replace_policy("user_roles", "tenant_isolation_user_roles", _USER_ROLES_EXPR_ORIGINAL)
    _replace_policy("interactions", "tenant_isolation", _INTERACTIONS_EXPR_ORIGINAL)
    for table, privs in _GRANTS.items():
        op.execute(f"REVOKE {privs} ON {table} FROM {RUNTIME_ROLE}")
