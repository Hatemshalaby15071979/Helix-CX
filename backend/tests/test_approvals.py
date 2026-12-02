"""Tests for approval-bound execution.

Each test pins one of the guards the mission names: an approval authorises one
operation, once, within its lifetime, for the requester who raised it, with the
payload that was approved, decided by someone else who still holds the right to
decide. A refusal must leave no handler side effect behind.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.deps import Principal
from app.models import (
    Approval,
    AuditEvent,
    Role,
    SupportCase,
    Tenant,
    User,
    UserRole,
)
from app.services.approvals import (
    ApprovalAlreadyExecutedError,
    ApprovalApproverInvalidError,
    ApprovalError,
    ApprovalExpiredError,
    ApprovalNotApprovedError,
    ApprovalNotFoundError,
    ApprovalNotRequiredError,
    ApprovalPayloadChangedError,
    ApprovalRequesterMismatchError,
    ApprovalSelfApprovalError,
    canonical,
    execute_approved,
    fingerprint,
    request_action_approval,
)
from app.services.tool_registry import ToolPermissionError

pytestmark = pytest.mark.usefixtures("test_roles")


async def _role(session, name: str) -> Role:
    return (await session.execute(select(Role).where(Role.name == name))).scalar_one()


async def _user(session, tenant: Tenant, roles: tuple[str, ...] = ("supervisor",)) -> User:
    user = User(
        email=f"user-{uuid.uuid4().hex[:8]}@example.com",
        full_name="User",
        password_hash="x",
        tenant_id=tenant.id,
        is_active=True,
    )
    session.add(user)
    await session.flush()
    for name in roles:
        session.add(UserRole(user_id=user.id, role_id=(await _role(session, name)).id))
    await session.commit()
    await session.refresh(user)
    return user


async def _principal(
    session, tenant: Tenant, roles: tuple[str, ...] = ("supervisor",)
) -> Principal:
    user = await _user(session, tenant, roles)
    return Principal(user=user, tenant_id=tenant.id, roles=roles)


async def _customer(session, tenant: Tenant):
    from app.models import Customer

    customer = Customer(
        tenant_id=tenant.id, name="عميل", email=f"{uuid.uuid4().hex[:6]}@example.com"
    )
    session.add(customer)
    await session.commit()
    return customer


async def _approve(session, approval: Approval, approver: Principal) -> Approval:
    approval.status = "approved"
    approval.approver_id = approver.user_id
    approval.approved_at = datetime.now(UTC)
    await session.commit()
    return approval


def _case_payload(customer_id) -> dict:
    return {
        "customer_id": str(customer_id),
        "subject": "مشكلة في الفاتورة",
        "description": "العميل يطلب مراجعة الفاتورة",
        "priority": "high",
    }


async def _cases(session, tenant: Tenant) -> list[SupportCase]:
    return list(
        (
            await session.execute(select(SupportCase).where(SupportCase.tenant_id == tenant.id))
        ).scalars()
    )


class TestFingerprint:
    def test_key_order_does_not_change_the_digest(self) -> None:
        assert fingerprint("t", {"a": 1, "b": 2}) == fingerprint("t", {"b": 2, "a": 1})

    def test_a_changed_value_changes_the_digest(self) -> None:
        assert fingerprint("t", {"a": 1}) != fingerprint("t", {"a": 2})

    def test_the_tool_name_is_part_of_the_digest(self) -> None:
        assert fingerprint("a", {"x": 1}) != fingerprint("b", {"x": 1})

    def test_canonical_is_stable_across_types(self) -> None:
        assert canonical({"a": uuid.UUID(int=0)}) == canonical({"a": str(uuid.UUID(int=0))})


class TestRequesting:
    async def test_request_binds_the_payload(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        assert approval.tool_name == "create_support_case"
        assert approval.action_fingerprint == fingerprint(
            "create_support_case", approval.tool_parameters
        )
        assert approval.expires_at is not None

    async def test_duplicate_request_returns_the_same_row(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        customer = await _customer(db_session, test_tenant)
        payload = _case_payload(customer.id)
        first = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=payload,
            description="open a case",
        )
        second = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=payload,
            description="open a case again",
        )
        assert first.id == second.id
        rows = (
            (await db_session.execute(select(Approval).where(Approval.tenant_id == test_tenant.id)))
            .scalars()
            .all()
        )
        assert len(rows) == 1

    async def test_a_different_payload_is_a_different_request(
        self, db_session, test_tenant
    ) -> None:
        requester = await _principal(db_session, test_tenant)
        customer = await _customer(db_session, test_tenant)
        a = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="a",
        )
        other = _case_payload(customer.id) | {"subject": "استرجاع مبلغ"}
        b = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=other,
            description="b",
        )
        assert a.id != b.id
        assert a.action_fingerprint != b.action_fingerprint

    async def test_a_read_tool_cannot_be_approved(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        with pytest.raises(ApprovalNotRequiredError):
            await request_action_approval(
                db_session,
                requester,
                tool_name="get_customer",
                parameters={"customer_id": str(uuid.uuid4())},
                description="read",
            )

    async def test_invalid_parameters_are_refused_before_storage(
        self, db_session, test_tenant
    ) -> None:
        requester = await _principal(db_session, test_tenant)
        with pytest.raises(ApprovalError):
            await request_action_approval(
                db_session,
                requester,
                tool_name="create_support_case",
                parameters={"subject": "x"},
                description="missing customer",
            )


class TestExecutionGuards:
    async def test_happy_path_creates_the_case_once(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        approver = await _principal(db_session, test_tenant, roles=("supervisor",))
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        await _approve(db_session, approval, approver)

        approval, interaction, output = await execute_approved(
            db_session, requester, approval_id=approval.id
        )

        assert approval.executed_at is not None
        assert approval.execution_interaction_id == interaction.id
        assert interaction.status == "completed"
        assert approval.before_state is None
        assert approval.after_state["case_id"] == str(output.case_id)
        cases = await _cases(db_session, test_tenant)
        assert len(cases) == 1
        assert cases[0].id == output.case_id

    async def test_pending_approval_is_refused(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        with pytest.raises(ApprovalNotApprovedError):
            await execute_approved(db_session, requester, approval_id=approval.id)
        assert await _cases(db_session, test_tenant) == []

    async def test_rejected_approval_is_refused(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        approver = await _principal(db_session, test_tenant, roles=("supervisor",))
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        approval.status = "rejected"
        approval.approver_id = approver.user_id
        await db_session.commit()
        with pytest.raises(ApprovalNotApprovedError):
            await execute_approved(db_session, requester, approval_id=approval.id)
        assert await _cases(db_session, test_tenant) == []

    async def test_expired_approval_is_refused_and_marked(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        approver = await _principal(db_session, test_tenant, roles=("supervisor",))
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        await _approve(db_session, approval, approver)
        approval.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await db_session.commit()

        with pytest.raises(ApprovalExpiredError):
            await execute_approved(db_session, requester, approval_id=approval.id)

        await db_session.refresh(approval)
        assert approval.status == "expired"
        assert approval.expired_at is not None
        assert await _cases(db_session, test_tenant) == []

    async def test_replay_is_refused(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        approver = await _principal(db_session, test_tenant, roles=("supervisor",))
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        await _approve(db_session, approval, approver)
        await execute_approved(db_session, requester, approval_id=approval.id)

        with pytest.raises(ApprovalAlreadyExecutedError):
            await execute_approved(db_session, requester, approval_id=approval.id)
        assert len(await _cases(db_session, test_tenant)) == 1

    async def test_modified_payload_is_refused(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        approver = await _principal(db_session, test_tenant, roles=("supervisor",))
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        await _approve(db_session, approval, approver)
        changed = _case_payload(customer.id) | {"subject": "طلب استرجاع"}

        with pytest.raises(ApprovalPayloadChangedError):
            await execute_approved(
                db_session, requester, approval_id=approval.id, tool_parameters=changed
            )
        assert await _cases(db_session, test_tenant) == []

    async def test_tampered_stored_payload_is_refused(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        approver = await _principal(db_session, test_tenant, roles=("supervisor",))
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        await _approve(db_session, approval, approver)
        approval.tool_parameters = _case_payload(customer.id) | {"subject": "آخر"}
        await db_session.commit()

        with pytest.raises(ApprovalPayloadChangedError):
            await execute_approved(db_session, requester, approval_id=approval.id)
        assert await _cases(db_session, test_tenant) == []

    async def test_requester_only(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        approver = await _principal(db_session, test_tenant, roles=("supervisor",))
        other = await _principal(db_session, test_tenant)
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        await _approve(db_session, approval, approver)
        with pytest.raises(ApprovalRequesterMismatchError):
            await execute_approved(db_session, other, approval_id=approval.id)
        assert await _cases(db_session, test_tenant) == []

    async def test_cross_tenant_approval_is_invisible(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        outsider_tenant = Tenant(
            name="Other",
            domain=f"o-{uuid.uuid4().hex[:6]}@example.com",
            email=f"o-{uuid.uuid4().hex[:6]}@example.com",
            is_active=True,
            settings={},
        )
        db_session.add(outsider_tenant)
        await db_session.commit()
        outsider = await _principal(db_session, outsider_tenant)
        with pytest.raises(ApprovalNotFoundError):
            await execute_approved(db_session, outsider, approval_id=approval.id)

    async def test_self_approval_is_refused(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant, roles=("supervisor",))
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        approval.status = "approved"
        approval.approver_id = requester.user_id
        approval.approved_at = datetime.now(UTC)
        await db_session.commit()
        with pytest.raises(ApprovalSelfApprovalError):
            await execute_approved(db_session, requester, approval_id=approval.id)
        assert await _cases(db_session, test_tenant) == []

    async def test_approver_without_deciding_permission_is_refused(
        self, db_session, test_tenant
    ) -> None:
        requester = await _principal(db_session, test_tenant)
        viewer = await _principal(db_session, test_tenant, roles=("viewer",))
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        await _approve(db_session, approval, viewer)
        with pytest.raises(ApprovalApproverInvalidError):
            await execute_approved(db_session, requester, approval_id=approval.id)
        assert await _cases(db_session, test_tenant) == []

    async def test_requester_permission_is_rechecked(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        approver = await _principal(db_session, test_tenant, roles=("supervisor",))
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        await _approve(db_session, approval, approver)
        stripped = Principal(user=requester.user, tenant_id=test_tenant.id, roles=())
        with pytest.raises(ToolPermissionError):
            await execute_approved(db_session, stripped, approval_id=approval.id)
        assert await _cases(db_session, test_tenant) == []


class TestUpdateAndAudit:
    async def test_update_records_before_and_after(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        approver = await _principal(db_session, test_tenant, roles=("supervisor",))
        customer = await _customer(db_session, test_tenant)
        case = SupportCase(
            tenant_id=test_tenant.id,
            customer_id=customer.id,
            case_number=f"CASE-{uuid.uuid4().hex[:8].upper()}",
            subject="قديم",
            description="وصف",
            status="open",
            priority="normal",
            version=1,
        )
        db_session.add(case)
        await db_session.commit()

        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="update_support_case",
            parameters={"case_id": str(case.id), "expected_version": 1, "status": "resolved"},
            description="resolve the case",
        )
        await _approve(db_session, approval, approver)
        approval, _, output = await execute_approved(db_session, requester, approval_id=approval.id)

        await db_session.refresh(case)
        assert case.status == "resolved"
        assert case.version == 2
        assert case.closed_at is not None
        assert approval.before_state["status"] == "open"
        assert approval.after_state["status"] == "resolved"
        assert output.version == 2

    async def test_execution_writes_a_complete_audit_trail(self, db_session, test_tenant) -> None:
        requester = await _principal(db_session, test_tenant)
        approver = await _principal(db_session, test_tenant, roles=("supervisor",))
        customer = await _customer(db_session, test_tenant)
        approval = await request_action_approval(
            db_session,
            requester,
            tool_name="create_support_case",
            parameters=_case_payload(customer.id),
            description="open a case",
        )
        await _approve(db_session, approval, approver)
        await execute_approved(db_session, requester, approval_id=approval.id)

        events = (
            (
                await db_session.execute(
                    select(AuditEvent).where(AuditEvent.resource_id == str(approval.id))
                )
            )
            .scalars()
            .all()
        )
        actions = {event.action for event in events}
        assert {"approval.requested", "approval.executed"} <= actions
        executed = next(e for e in events if e.action == "approval.executed")
        assert executed.details["fingerprint"] == approval.action_fingerprint
        assert executed.details["approver_id"] == str(approver.user_id)
        # G18: audit details no longer duplicate tool state; the authoritative
        # before/after copy stays on the approval row.
        await db_session.refresh(approval)
        assert approval.after_state["case_id"]
