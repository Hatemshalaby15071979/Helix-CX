"""Customer management endpoints.

Every query is constrained by the tenant of the authenticated caller. A
customer belonging to another tenant is reported as 404, not 403: confirming
that an id exists elsewhere is itself a leak.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Principal, require
from app.core.permissions import Permission
from app.db import get_session
from app.db.tenant_context import commit_and_refresh
from app.models import Customer
from app.schemas import CustomerCreate, CustomerRead, CustomerUpdate
from app.services.customers import DuplicateCustomerError
from app.services.customers import create_customer as create_customer_record

customers_router = APIRouter(prefix="/customers")

_NOT_FOUND = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")


async def _get_owned(
    session: AsyncSession, customer_id: uuid.UUID, tenant_id: uuid.UUID
) -> Customer:
    """Load a customer only if it belongs to ``tenant_id``."""
    row = (
        await session.execute(
            select(Customer).where(Customer.id == customer_id, Customer.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise _NOT_FOUND
    return row


@customers_router.get("", response_model=list[CustomerRead])
async def list_customers(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    search: str | None = Query(
        None, max_length=255, description="Match business name, name, phone or email"
    ),
    principal: Principal = Depends(require(Permission.CUSTOMER_READ)),
    session: AsyncSession = Depends(get_session),
) -> list[Customer]:
    """List the caller's customers with optional search and pagination."""
    query = select(Customer).where(Customer.tenant_id == principal.tenant_id)

    if search:
        term = f"%{search}%"
        query = query.where(
            or_(
                Customer.business_name.ilike(term),
                Customer.name.ilike(term),
                Customer.phone.ilike(term),
                Customer.email.ilike(term),
            )
        )

    query = query.order_by(Customer.created_at.desc()).offset(skip).limit(limit)
    return list((await session.execute(query)).scalars())


@customers_router.get("/{customer_id}", response_model=CustomerRead)
async def get_customer(
    customer_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CUSTOMER_READ)),
    session: AsyncSession = Depends(get_session),
) -> Customer:
    """Get one customer owned by the caller's tenant."""
    return await _get_owned(session, customer_id, principal.tenant_id)


@customers_router.post("", response_model=CustomerRead, status_code=status.HTTP_201_CREATED)
async def create_customer(
    payload: CustomerCreate,
    principal: Principal = Depends(require(Permission.CUSTOMER_WRITE)),
    session: AsyncSession = Depends(get_session),
) -> Customer:
    """Create a customer in the caller's tenant."""
    try:
        return await create_customer_record(session, tenant_id=principal.tenant_id, payload=payload)
    except DuplicateCustomerError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A customer with this business name already exists",
        ) from exc


@customers_router.patch("/{customer_id}", response_model=CustomerRead)
async def update_customer(
    customer_id: uuid.UUID,
    payload: CustomerUpdate,
    principal: Principal = Depends(require(Permission.CUSTOMER_WRITE)),
    session: AsyncSession = Depends(get_session),
) -> Customer:
    """Apply a partial update to a customer in the caller's tenant."""
    customer = await _get_owned(session, customer_id, principal.tenant_id)

    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(customer, field, value)

    await commit_and_refresh(session, customer, customer.tenant_id)
    return customer


@customers_router.delete("/{customer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_customer(
    customer_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CUSTOMER_DELETE)),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Delete a customer in the caller's tenant."""
    customer = await _get_owned(session, customer_id, principal.tenant_id)
    await session.delete(customer)
    await session.commit()
