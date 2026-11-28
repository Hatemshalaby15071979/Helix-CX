"""Explicit role-to-permission matrix.

Authorisation is deny-by-default: a role that is not listed here grants
nothing, and a permission that is not listed for a role is not granted. Adding
a route therefore requires adding a permission, not merely a role check.
"""

from collections.abc import Iterable
from enum import StrEnum


class Permission(StrEnum):
    """Every action the application can authorise."""

    CUSTOMER_READ = "customer:read"
    CUSTOMER_WRITE = "customer:write"
    CUSTOMER_DELETE = "customer:delete"

    CONVERSATION_READ = "conversation:read"
    CONVERSATION_WRITE = "conversation:write"
    CONVERSATION_ESCALATE = "conversation:escalate"

    DOCUMENT_READ = "document:read"
    DOCUMENT_WRITE = "document:write"
    DOCUMENT_DELETE = "document:delete"

    APPROVAL_READ = "approval:read"
    APPROVAL_REQUEST = "approval:request"
    APPROVAL_DECIDE = "approval:decide"

    TOOL_EXECUTE = "tool:execute"

    AUDIT_READ = "audit:read"

    USER_READ = "user:read"
    USER_WRITE = "user:write"

    TENANT_MANAGE = "tenant:manage"


_ALL = frozenset(Permission)

ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    "superadmin": _ALL,
    "admin": _ALL - {Permission.TENANT_MANAGE},
    "manager": frozenset(
        {
            Permission.CUSTOMER_READ,
            Permission.CUSTOMER_WRITE,
            Permission.CUSTOMER_DELETE,
            Permission.CONVERSATION_READ,
            Permission.CONVERSATION_WRITE,
            Permission.CONVERSATION_ESCALATE,
            Permission.DOCUMENT_READ,
            Permission.DOCUMENT_WRITE,
            Permission.DOCUMENT_DELETE,
            Permission.APPROVAL_READ,
            Permission.APPROVAL_REQUEST,
            Permission.APPROVAL_DECIDE,
            Permission.TOOL_EXECUTE,
            Permission.AUDIT_READ,
            Permission.USER_READ,
        }
    ),
    "supervisor": frozenset(
        {
            Permission.CUSTOMER_READ,
            Permission.CUSTOMER_WRITE,
            Permission.CONVERSATION_READ,
            Permission.CONVERSATION_WRITE,
            Permission.CONVERSATION_ESCALATE,
            Permission.DOCUMENT_READ,
            Permission.APPROVAL_READ,
            Permission.APPROVAL_REQUEST,
            Permission.APPROVAL_DECIDE,
            Permission.AUDIT_READ,
            Permission.USER_READ,
        }
    ),
    "agent": frozenset(
        {
            Permission.CUSTOMER_READ,
            Permission.CONVERSATION_READ,
            Permission.CONVERSATION_WRITE,
            Permission.DOCUMENT_READ,
            Permission.APPROVAL_READ,
            Permission.APPROVAL_REQUEST,
            Permission.TOOL_EXECUTE,
        }
    ),
    "kbase": frozenset(
        {
            Permission.CUSTOMER_READ,
            Permission.DOCUMENT_READ,
            Permission.DOCUMENT_WRITE,
            Permission.DOCUMENT_DELETE,
        }
    ),
    "auditor": frozenset(
        {
            Permission.AUDIT_READ,
            Permission.CUSTOMER_READ,
            Permission.CONVERSATION_READ,
            Permission.DOCUMENT_READ,
            Permission.APPROVAL_READ,
        }
    ),
    "viewer": frozenset(
        {
            Permission.CUSTOMER_READ,
            Permission.CONVERSATION_READ,
            Permission.DOCUMENT_READ,
        }
    ),
}


def permissions_for(roles: Iterable[str]) -> frozenset[Permission]:
    """Union of the permissions granted by the given roles."""
    granted: set[Permission] = set()
    for role in roles:
        granted.update(ROLE_PERMISSIONS.get(role, frozenset()))
    return frozenset(granted)


def has_permission(roles: Iterable[str], permission: Permission) -> bool:
    """True when any of the roles grants ``permission``."""
    return permission in permissions_for(roles)


def has_all_permissions(roles: Iterable[str], required: Iterable[Permission]) -> bool:
    """True when the roles grant every permission in ``required``."""
    granted = permissions_for(roles)
    return all(permission in granted for permission in required)


def has_any_permission(roles: Iterable[str], required: Iterable[Permission]) -> bool:
    """True when the roles grant at least one permission in ``required``."""
    granted = permissions_for(roles)
    return any(permission in granted for permission in required)
