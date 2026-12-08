"""Tool definitions and the interaction log.

Tool parameter schemas deliberately contain no tenant, sender or requester
field. Those values are supplied by the server from the authenticated caller,
so a model that is talked into "search tenant X" cannot widen its own scope.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.knowledge import get_embedder
from app.core.deps import Principal, require
from app.core.permissions import Permission
from app.db import get_session
from app.db.tenant_context import commit_and_refresh
from app.models import Interaction
from app.services.tool_registry import (
    ToolContext,
    ToolError,
    dispatch_tool,
    get_tool,
    tool_definitions,
)

tools_router = APIRouter(prefix="/tools")


class InteractionCreate(BaseModel):
    """An interaction record. Ownership fields come from the caller."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tool_name: str = Field(min_length=1, max_length=100)
    tool_parameters: dict = Field(default_factory=dict)
    conversation_id: uuid.UUID | None = None
    requires_approval: bool = False
    approval_id: uuid.UUID | None = None


class InteractionRead(BaseModel):
    """Interaction as returned to a client."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    agent_id: uuid.UUID
    tool_name: str
    status: str
    requires_approval: bool
    approval_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    created_at: datetime
    completed_at: datetime | None


@tools_router.get("", response_model=dict)
async def list_tool_definitions(
    _: Principal = Depends(require(Permission.TOOL_EXECUTE)),
) -> dict:
    """List the tool contracts a caller with tool permission may invoke."""
    return {"tools": tool_definitions()}


@tools_router.get("/interactions", response_model=list[InteractionRead])
async def list_interactions(
    agent_id: uuid.UUID | None = Query(None),
    tool_name: str | None = Query(None, max_length=100),
    status_filter: str | None = Query(None, alias="status", max_length=20),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    principal: Principal = Depends(require(Permission.AUDIT_READ)),
    session: AsyncSession = Depends(get_session),
) -> list[Interaction]:
    """List tool interactions in the caller's tenant."""
    query = select(Interaction).where(Interaction.tenant_id == principal.tenant_id)
    if agent_id:
        query = query.where(Interaction.agent_id == agent_id)
    if tool_name:
        query = query.where(Interaction.tool_name == tool_name)
    if status_filter:
        query = query.where(Interaction.status == status_filter)
    query = query.order_by(Interaction.created_at.desc()).offset(skip).limit(limit)
    return list((await session.execute(query)).scalars())


@tools_router.post(
    "/interactions", response_model=InteractionRead, status_code=status.HTTP_201_CREATED
)
async def create_interaction(
    payload: InteractionCreate,
    principal: Principal = Depends(require(Permission.TOOL_EXECUTE)),
    session: AsyncSession = Depends(get_session),
) -> Interaction:
    """Record the start of a tool invocation for the authenticated agent."""
    try:
        get_tool(payload.tool_name)
    except ToolError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc

    interaction = Interaction(
        tenant_id=principal.tenant_id,
        agent_id=principal.user_id,
        tool_name=payload.tool_name,
        tool_parameters=payload.tool_parameters,
        conversation_id=payload.conversation_id,
        requires_approval=payload.requires_approval,
        approval_id=payload.approval_id,
        status="pending",
    )
    session.add(interaction)
    await commit_and_refresh(session, interaction, interaction.tenant_id)
    return interaction


@tools_router.get("/interactions/{interaction_id}", response_model=InteractionRead)
async def get_interaction(
    interaction_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.AUDIT_READ)),
    session: AsyncSession = Depends(get_session),
) -> Interaction:
    """Get one interaction in the caller's tenant."""
    interaction = (
        await session.execute(
            select(Interaction).where(
                Interaction.id == interaction_id,
                Interaction.tenant_id == principal.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if interaction is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interaction not found")
    return interaction


@tools_router.get("/{tool_name}", response_model=dict)
async def get_tool_definition(
    tool_name: str,
    _: Principal = Depends(require(Permission.TOOL_EXECUTE)),
) -> dict:
    """Get a single tool contract."""
    try:
        return get_tool(tool_name).definition()
    except ToolError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.message) from exc


class ToolExecuteRequest(BaseModel):
    """A proposed tool call. The server supplies tenant and actor."""

    model_config = ConfigDict(extra="forbid")

    arguments: dict = Field(default_factory=dict)


class ToolExecuteResponse(BaseModel):
    tool: str
    interaction_id: uuid.UUID
    duration_ms: int
    output: dict


_TOOL_ERROR_STATUS = {
    "unknown_tool": status.HTTP_404_NOT_FOUND,
    "tool_disabled": status.HTTP_409_CONFLICT,
    "permission_denied": status.HTTP_403_FORBIDDEN,
    "invalid_arguments": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "not_found": status.HTTP_404_NOT_FOUND,
    "execution_failed": status.HTTP_502_BAD_GATEWAY,
}


@tools_router.post("/{tool_name}/execute", response_model=ToolExecuteResponse)
async def execute_tool(
    tool_name: str,
    payload: ToolExecuteRequest,
    principal: Principal = Depends(require(Permission.TOOL_EXECUTE)),
    session: AsyncSession = Depends(get_session),
    embedder=Depends(get_embedder),
) -> ToolExecuteResponse:
    """Run one tool call through the deterministic dispatcher.

    Authorisation is decided here and inside the dispatcher from the
    authenticated principal; nothing in the body can widen it.
    """
    ctx = ToolContext(session=session, principal=principal, embedder=embedder)
    try:
        execution = await dispatch_tool(ctx, tool_name, payload.arguments)
    except ToolError as exc:
        raise HTTPException(
            status_code=_TOOL_ERROR_STATUS.get(exc.code, status.HTTP_400_BAD_REQUEST),
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return ToolExecuteResponse(
        tool=execution.tool,
        interaction_id=execution.interaction_id,
        duration_ms=execution.duration_ms,
        output=execution.output.model_dump(mode="json"),
    )
