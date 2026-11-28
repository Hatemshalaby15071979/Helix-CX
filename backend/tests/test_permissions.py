"""Unit tests for the role/permission matrix."""

import pytest

from app.core.permissions import (
    ROLE_PERMISSIONS,
    Permission,
    has_all_permissions,
    has_any_permission,
    has_permission,
    permissions_for,
)


class TestMatrixShape:
    def test_every_role_in_the_model_has_an_entry(self):
        from app.models import Role

        assert set(ROLE_PERMISSIONS) == set(Role.ROLES)

    def test_unknown_role_grants_nothing(self):
        assert permissions_for(["root"]) == frozenset()
        assert permissions_for([]) == frozenset()

    def test_superadmin_holds_every_permission(self):
        assert permissions_for(["superadmin"]) == frozenset(Permission)

    def test_admin_cannot_manage_tenants(self):
        assert not has_permission(["admin"], Permission.TENANT_MANAGE)
        assert has_permission(["superadmin"], Permission.TENANT_MANAGE)


class TestDenyByDefault:
    @pytest.mark.parametrize(
        "role,forbidden",
        [
            ("agent", Permission.CUSTOMER_WRITE),
            ("agent", Permission.CUSTOMER_DELETE),
            ("agent", Permission.DOCUMENT_WRITE),
            ("agent", Permission.APPROVAL_DECIDE),
            ("viewer", Permission.CONVERSATION_WRITE),
            ("viewer", Permission.TOOL_EXECUTE),
            ("auditor", Permission.DOCUMENT_WRITE),
            ("auditor", Permission.APPROVAL_DECIDE),
            ("kbase", Permission.CONVERSATION_WRITE),
            ("supervisor", Permission.DOCUMENT_WRITE),
            ("supervisor", Permission.USER_WRITE),
        ],
    )
    def test_role_does_not_grant(self, role, forbidden):
        assert not has_permission([role], forbidden)

    @pytest.mark.parametrize(
        "role,allowed",
        [
            ("agent", Permission.CUSTOMER_READ),
            ("agent", Permission.TOOL_EXECUTE),
            ("agent", Permission.CONVERSATION_WRITE),
            ("supervisor", Permission.APPROVAL_DECIDE),
            ("supervisor", Permission.CONVERSATION_ESCALATE),
            ("kbase", Permission.DOCUMENT_DELETE),
            ("auditor", Permission.AUDIT_READ),
            ("viewer", Permission.DOCUMENT_READ),
        ],
    )
    def test_role_grants(self, role, allowed):
        assert has_permission([role], allowed)


class TestCombinations:
    def test_multiple_roles_union(self):
        roles = ["viewer", "kbase"]
        assert has_permission(roles, Permission.DOCUMENT_WRITE)
        assert has_permission(roles, Permission.CUSTOMER_READ)

    def test_has_all_requires_every_permission(self):
        assert has_all_permissions(
            ["manager"], [Permission.CUSTOMER_READ, Permission.APPROVAL_DECIDE]
        )
        assert not has_all_permissions(
            ["manager"], [Permission.CUSTOMER_READ, Permission.TENANT_MANAGE]
        )

    def test_has_any_requires_one(self):
        assert has_any_permission(["viewer"], [Permission.TENANT_MANAGE, Permission.DOCUMENT_READ])
        assert not has_any_permission(["viewer"], [Permission.TENANT_MANAGE, Permission.USER_WRITE])

    def test_duplicate_roles_do_not_widen_scope(self):
        assert permissions_for(["agent", "agent"]) == permissions_for(["agent"])
