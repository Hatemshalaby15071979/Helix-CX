"""Customer creation shared by the JSON API and the HTMX form.

The tenant always comes from the authenticated principal. The duplicate rule
lives here so the browser form and the API cannot disagree about what is
allowed.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tenant_context import commit_and_refresh
from app.models import Customer
from app.schemas.customer import CustomerCreate


class DuplicateCustomerError(Exception):
    """A customer with this business name already exists in the tenant."""


async def create_customer(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    payload: CustomerCreate,
) -> Customer:
    """Insert one customer for ``tenant_id`` or raise ``DuplicateCustomerError``."""
    if payload.business_name:
        duplicate = (
            await session.execute(
                select(Customer.id).where(
                    Customer.tenant_id == tenant_id,
                    Customer.business_name == payload.business_name,
                )
            )
        ).scalar_one_or_none()
        if duplicate is not None:
            raise DuplicateCustomerError("a customer with this business name already exists")

    customer = Customer(tenant_id=tenant_id, **payload.model_dump(exclude_none=False))
    session.add(customer)
    await commit_and_refresh(session, customer, tenant_id)
    return customer
