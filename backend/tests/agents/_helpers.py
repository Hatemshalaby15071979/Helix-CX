"""Shared fixtures for agent graph tests.

Each fixture creates its own tenant and users so cross-tenant assertions are
clean. The graph is built per-test against a fresh context, so no fixture
leaks state between tests.

Usage (in a test module)::

    pytestmark = pytest.mark.usefixtures("test_roles")

    async def test_...(db_session, test_tenant, ...):
        user = await make_user(db_session, test_tenant, ("agent",))
        ctx  = make_context(user, test_tenant, ("agent",), conversation_id, ...)
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from app.agents.context import AgentExecutionContext, thread_id_for
from app.core.deps import Principal
from app.models import Customer, Role, Tenant, User, UserRole


async def make_user(
    session,
    tenant: Tenant,
    roles: tuple[str, ...] = ("agent",),
) -> User:
    """Create a user in ``tenant`` with the given role names.

    The role names must already exist (the ``test_roles`` fixture creates
    the default set). Returns the user with its relationships refreshed so
    ``user.active_role_names`` is populated.
    """
    user = User(
        email=f"u-{uuid.uuid4().hex[:12]}@example.com",
        full_name="Graph Test User",
        password_hash="x",
        tenant_id=tenant.id,
        is_active=True,
    )
    session.add(user)
    await session.flush()

    for role_name in roles:
        role = (
            await session.execute(select(Role).where(Role.name == role_name))
        ).scalar_one()
        session.add(UserRole(user_id=user.id, role_id=role.id))
    await session.flush()
    await session.refresh(user)
    return user


def make_principal(user: User, tenant: Tenant, roles: tuple[str, ...]) -> Principal:
    """A trusted principal built the same way the API boundary builds one."""
    return Principal(user=user, tenant_id=tenant.id, roles=roles)


def make_context(
    user: User,
    tenant: Tenant,
    roles: tuple[str, ...],
    conversation_id: uuid.UUID,
    *,
    turn_index: int = 0,
    initial_input: dict | None = None,
) -> AgentExecutionContext:
    """The trusted execution context for one conversation turn.

    This is the *only* way a test may build a context: it takes the real
    user row, the real tenant, and the real role names — never values the
    model or a caller can supply.
    """
    principal = make_principal(user, tenant, roles)
    return AgentExecutionContext(
        principal=principal,
        conversation_id=conversation_id,
        execution_thread=thread_id_for(tenant.id, conversation_id, turn_index),
        turn_index=turn_index,
        initial_input=initial_input or {},
    )


async def make_customer(session, tenant: Tenant) -> Customer:
    """A customer row the read tools can find."""
    customer = Customer(
        tenant_id=tenant.id,
        name="عميل تجريبي",
        email=f"c-{uuid.uuid4().hex[:8]}@example.com",
        phone="+966500000000",
    )
    session.add(customer)
    await session.flush()
    return customer

