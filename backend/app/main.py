"""Main FastAPI application entry point."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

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
from app.core.logging import configure_logging, new_request_id
from app.db import close_db
from app.services.throttling import verify_redis_available
from app.web import web_router


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    """Lifespan event handler for startup and shutdown."""
    configure_logging()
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
    # In production, do not expose interactive docs / OpenAPI schema.
    openapi_url=(None if settings.is_production else f"{settings.API_V1_STR}/openapi.json"),
    docs_url=(None if settings.is_production else "/docs"),
    redoc_url=(None if settings.is_production else "/redoc"),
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

# Serve vendored, version-pinned frontend assets (no external CDN dependency).
_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


def _cors_origins() -> list[str]:
    """Explicit CORS origin allowlist. Wildcards are rejected with credentials."""
    raw = settings.BACKEND_CORS_ORIGINS or []
    if isinstance(raw, str):
        raw = [o.strip() for o in raw.split(",") if o.strip()]
    origins: list[str] = []
    for o in raw:
        o = str(o).strip()
        if not o:
            continue
        if o == "*":
            # Never allow credentialed wildcard; production guardrails reject it
            # in Settings; drop defensively here too.
            continue
        origins.append(o)
    return origins


# =====================================================================
# CORS — registered EXACTLY ONCE. Explicit origin allowlist; no wildcard
# when credentials are enabled. Narrow methods/headers. See
# docs/SECURITY_HARDENING.md.
# =====================================================================
_CORS_ALLOW_ORIGINS = _cors_origins()
_CORS_ALLOW_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
_CORS_ALLOW_HEADERS = [
    "Authorization",
    "Content-Type",
    "X-CSRF-Token",
    "X-Request-ID",
    "Accept",
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ALLOW_ORIGINS,
    allow_credentials=True,
    allow_methods=_CORS_ALLOW_METHODS,
    allow_headers=_CORS_ALLOW_HEADERS,
)

# =====================================================================
# Security headers — applied ONCE here; not duplicated anywhere else.
# =====================================================================
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": (
        "accelerometer=(), ambient-light-sensor=(), autoplay=(), battery=(), "
        "camera=(), display-capture=(), geolocation=(), gyroscope=(), "
        "magnetometer=(), microphone=(), midi=(), payment=(), usb=(), "
        "fullscreen=(self), picture-in-picture=(self)"
    ),
    # No external CDN anymore; assets are self-hosted. 'unsafe-inline' retained
    # for templates' inline scripts/styles; 'unsafe-eval' is NOT enabled.
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
}
# HSTS value only emitted on secure requests (https) in production.
_HSTS_VALUE = "max-age=31536000; includeSubDomains"


@app.middleware("http")
async def request_correlation(request, call_next):
    """Attach a request correlation id (X-Request-ID) to request + response."""
    request_id = request.headers.get("X-Request-ID") or new_request_id()
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


@app.middleware("http")
async def request_size_limit(request, call_next):
    """Reject oversized request bodies early (defense in depth)."""
    cl = request.headers.get("content-length")
    if cl is not None:
        try:
            if int(cl) > settings.MAX_REQUEST_BYTES:
                return JSONResponse(status_code=413, content={"detail": "Request body too large"})
        except ValueError:
            return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length"})
    return await call_next(request)


@app.middleware("http")
async def security_headers(request, call_next):
    """Attach browser hardening headers to every response (set once).

    HSTS is emitted only for secure (https) requests in production; it is never
    sent on plain http or in non-production. ``unsafe-eval`` is not enabled;
    ``unsafe-inline`` remains because server-rendered templates carry inline
    scripts/styles (not a nonce-based CSP — see docs/SECURITY_HARDENING.md).
    """
    response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    secure_request = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
    if settings.is_production and secure_request:
        response.headers.setdefault("Strict-Transport-Security", _HSTS_VALUE)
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
