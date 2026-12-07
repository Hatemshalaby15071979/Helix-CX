"""Fail-closed startup guard for the PostgreSQL runtime role (P4.2.5-A, R13-G).

Production must connect as a role that cannot bypass Row-Level Security. A
superuser, or any role with ``BYPASSRLS``, silently defeats every
``tenant_isolation`` policy, so the application refuses to start rather than
serve with tenant isolation switched off. The check runs against
``current_user``, so it holds whether the app logs in directly as the runtime
role or reaches it through a login role that ``SET ROLE`` s into it.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

ROLE_QUERY = "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"


async def assert_runtime_role_safe(conn: AsyncConnection) -> None:
    """Raise ``RuntimeError`` when the connected role can bypass RLS.

    ``conn`` is an async SQLAlchemy connection (anything with an awaitable
    ``execute`` returning a result with ``first()``). A missing row is treated
    as unsafe: an unreadable role must never be assumed safe.
    """
    row = (await conn.execute(text(ROLE_QUERY))).first()
    if not row or row[0] or row[1]:
        raise RuntimeError(f"main database runtime role is unsafe: {row}")
