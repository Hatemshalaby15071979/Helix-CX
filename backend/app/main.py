"""Main FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    approvals_router,
    auth_router,
    conversations_router,
    customers_router,
    health_router,
    knowledge_router,
    tools_router,
)
from app.core.config import settings
from app.db import close_db
from app.services.throttling import verify_redis_available
from app.web import web_router


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    """Lifespan event handler for startup and shutdown."""
    # Verify the embedding provider agrees with the schema before serving
    # traffic. A mismatch here would corrupt every vector write, so in
    # production it is fatal; elsewhere it is reported loudly but tolerated so
    # that the UI and non-AI endpoints remain usable offline.
    if settings.EMBEDDING_PROBE_ON_STARTUP:
        from app.services.embeddings import (
            EmbeddingError,
            OllamaEmbeddingClient,
            assert_schema_matches,
        )

        assert_schema_matches(768)
        try:
            contract = await OllamaEmbeddingClient().probe()
            app_instance.state.embedding_contract = contract.as_dict()
            app_instance.state.embedding_ready = True
        except EmbeddingError as exc:
            app_instance.state.embedding_ready = False
            app_instance.state.embedding_error = str(exc)
            if settings.ENVIRONMENT == "production":
                raise
            print(f"[startup] embedding provider unavailable: {exc}")

    # The chat model is checked the same way. Without it every answer attempt
    # ends in ``provider_unavailable``, so a deployment should learn about it
    # at startup rather than at the first customer question.
    if settings.CHAT_PROBE_ON_STARTUP:
        from app.services.chat import probe_chat_model

        chat_state = await probe_chat_model()
        app_instance.state.chat_model = chat_state
        app_instance.state.chat_ready = chat_state["available"]
        if not chat_state["available"]:
            message = chat_state["reason"] or "model is not installed on the provider"
            if settings.ENVIRONMENT == "production":
                raise RuntimeError(
                    f"configured chat model {chat_state['model']} is unavailable: {message}"
                )
            print(f"[startup] chat model unavailable: {message}")

    # Verify Redis is reachable so throttling can count login attempts.
    # In production a Redis outage must be fatal (fail-safe = do not serve);
    # elsewhere we warn but continue so the UI and non-auth endpoints remain
    # usable when Redis is temporarily down.
    try:
        await verify_redis_available(timeout=5.0)
        app_instance.state.redis_ready = True
    except Exception as exc:
        app_instance.state.redis_ready = False
        app_instance.state.redis_error = str(exc)
        if settings.is_production:
            raise RuntimeError(f"Redis unavailable at startup: {exc}") from exc
        print(f"[startup] Redis unavailable: {exc}")

    yield
    # Release the connection pool so a restart does not leak sockets.
    await close_db()


app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    openapi_tags=[
        {"name": "health", "description": "Health check endpoints"},
        {"name": "auth", "description": "Authentication and authorization"},
        {"name": "customers", "description": "Customer management"},
        {"name": "knowledge", "description": "Knowledge base management"},
        {"name": "tools", "description": "Tool definitions and execution"},
        {"name": "approvals", "description": "Approval workflow management"},
    ],
    lifespan=lifespan,
)

# Set all CORS enabled origins
if settings.BACKEND_CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.BACKEND_CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://unpkg.com https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "img-src 'self' data:; font-src 'self' https://cdn.jsdelivr.net; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
}


@app.middleware("http")
async def security_headers(request, call_next):
    """Attach the browser hardening headers to every response.

    ``unsafe-inline`` is present because the templates carry small inline
    scripts and Bootstrap styles; the allowed origins are limited to the two
    CDNs the templates actually use. This is stricter than no policy, but it is
    not a nonce-based CSP and is recorded as such in SECURITY_FINDINGS.md.
    """
    response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


# =============================================================================
# Include API Routers
# =============================================================================

# health_router has no prefix, so /api/v1 is added here; every other router
# carries its own prefix (/auth, /knowledge, /customers, /tools, /approvals),
# which keeps catch-all routes from shadowing sibling collections.
app.include_router(health_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(knowledge_router, prefix="/api/v1")
app.include_router(customers_router, prefix="/api/v1")
app.include_router(conversations_router, prefix="/api/v1")
app.include_router(tools_router, prefix="/api/v1")
app.include_router(approvals_router, prefix="/api/v1")

# Server-rendered HTMX surface. It authenticates from a signed cookie and
# enforces CSRF on every state-changing request; see app/web.py.
app.include_router(web_router)
