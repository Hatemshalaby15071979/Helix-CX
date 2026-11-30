"""API module initialization and router aggregation."""

from app.api.agents import agents_router
from app.api.approvals import approvals_router
from app.api.auth import auth_router
from app.api.conversations import conversations_router
from app.api.customers import customers_router
from app.api.health import health_router
from app.api.knowledge import knowledge_router
from app.api.tools import tools_router
from app.api.voice import voice_router
from app.core.deps import get_current_principal, get_current_user

__all__ = [
    "health_router",
    "auth_router",
    "customers_router",
    "conversations_router",
    "knowledge_router",
    "tools_router",
    "approvals_router",
    "voice_router",
    "agents_router",
    "get_current_user",
    "get_current_principal",
]
