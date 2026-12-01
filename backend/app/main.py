"""Main FastAPI application entry point."""

import asyncio
import secrets as _secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import (
    agents_router,
    approvals_router,
    auth_router,
    conversations_router,
    customers_router,
    health_router,
    knowledge_router,
    tools_router,
    voice_router,
)
from app.core.config import log_active_waivers, settings
from app.core.logging import configure_logging, new_request_id
from app.db import AsyncSessionLocal, close_db
from app.observability.metrics import (
    HTTP_FAILURES,
    HTTP_LATENCY,
    HTTP_REQUESTS,
    REGISTRY,
    set_circuit_state,
)
from app.observability.tracing import configure_tracing
from app.services.api_rate_limit import RateLimitError, check_rate_limit
from app.services.throttling import verify_redis_available
from app.web import web_router
from app.web_enterprise import enterprise_router


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    """Lifespan event handler for startup and shutdown."""
    configure_logging()
    log_active_waivers(settings)
    configure_tracing()
    set_circuit_state("ollama", "closed")
    # Verify the embedding provider agrees with the schema before serving
    # traffic. A mismatch here would corrupt every vector write, so in
    # production it is fatal; elsewhere it is reported loudly but tolerated so
    # that the UI and non-AI endpoints remain usable offline.
    if settings.EMBEDDING_PROBE_ON_STARTUP:
        from app.services.embeddings import (
            EmbeddingError,
            OllamaEmbeddingClient,
            assert_live_schema_matches,
        )

        await assert_live_schema_matches(settings.EMBEDDING_DIMENSIONS)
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

    # Validate main DB runtime role in production (P4.2.5-A).
    if settings.is_production:
        try:
            from sqlalchemy import text

            from app.db import engine

            async with engine.connect() as conn:
                row = (
                    await conn.execute(
                        text(
                            "SELECT rolsuper, rolbypassrls FROM pg_roles "
                            "WHERE rolname = current_user"
                        )
                    )
                ).first()
            if not row or row[0] or row[1]:
                raise RuntimeError(f"main database runtime role is unsafe: {row}")
        except Exception:
            raise

    # Validate the HMAC-authenticated tenant-context boundary using the actual
    # runtime credentials (P4.2.7). Production refuses to start if the verifier
    # is absent, mis-owned, readable by runtime, or rejects our minted tokens.
    if settings.is_production:
        from app.db.tenant_context_validation import (
            assert_tenant_context_safe,
            validate_tenant_context_mechanism,
        )

        assert_tenant_context_safe(await validate_tenant_context_mechanism(settings.DATABASE_URL))

    checkpoint_manager = None
    try:
        from app.agents.checkpointer import (
            close_checkpoint_manager,
            create_checkpoint_manager,
            set_checkpoint_manager,
        )

        checkpoint_manager = await create_checkpoint_manager(
            strict_runtime_role=settings.is_production,
            # Alembic owns the checkpoint schema in production; the runtime
            # role has no CREATE privilege and setup() would fail on the
            # already-existing tables.
            run_setup=not settings.is_production,
        )
        set_checkpoint_manager(checkpoint_manager)
        app_instance.state.checkpointer_ready = True
    except Exception as exc:
        app_instance.state.checkpointer_ready = False
        app_instance.state.checkpointer_error = str(exc)
        if settings.is_production:
            raise
        print(f"[startup] agent checkpointer unavailable: {exc}")

    # Durable resume-dispatch worker (P4.2.9). It claims events committed by
    # the approval endpoint and resumes the graph via persisted trusted state.
    dispatcher_stop = asyncio.Event()
    dispatcher_task = None
    if checkpoint_manager is not None:
        from app.services.agent_resume import resume_from_dispatch
        from app.services.resume_dispatcher import dispatcher_loop

        dispatcher_task = asyncio.create_task(
            dispatcher_loop(
                AsyncSessionLocal,
                worker_id=f"helix-{_secrets.token_hex(4)}",
                resume_fn=resume_from_dispatch,
                stop=dispatcher_stop,
            )
        )

    try:
        yield
    finally:
        if dispatcher_task is not None:
            dispatcher_stop.set()
            dispatcher_task.cancel()
            try:
                await dispatcher_task
            except asyncio.CancelledError:
                pass
        if checkpoint_manager is not None:
            from app.agents.checkpointer import close_checkpoint_manager, set_checkpoint_manager

            try:
                await close_checkpoint_manager(checkpoint_manager)
            finally:
                set_checkpoint_manager(None)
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
        "accelerometer=(), autoplay=(), "
        "camera=(), display-capture=(), geolocation=(), gyroscope=(), "
        "magnetometer=(), microphone=(), midi=(), payment=(), usb=(), "
        "fullscreen=(self), picture-in-picture=(self)"
    ),
    # No external CDN anymore; assets are self-hosted. 'unsafe-inline' retained
    # for templates' inline scripts/styles; 'unsafe-eval' is NOT enabled.
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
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
async def observability_and_rate_limit(request, call_next):
    """Single HTTP middleware for metrics + distributed rate limiting."""
    started = time.perf_counter()
    try:
        limited = await check_rate_limit(request)
    except RateLimitError:
        return JSONResponse(
            status_code=503,
            content={"detail": "Rate limiting temporarily unavailable"},
        )
    if limited and limited.get("limited"):
        response = JSONResponse(
            status_code=429,
            content={"detail": "Too many requests"},
            headers={
                "Retry-After": str(limited["retry_after"]),
                "X-RateLimit-Limit": str(limited["limit"]),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(limited["reset"]),
            },
        )
        status = 429
    else:
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            status = 500
            raise
        if not limited:
            response.headers.setdefault(
                "X-RateLimit-Limit", str(settings.API_RATE_LIMIT_DEFAULT_RPM)
            )
            response.headers.setdefault(
                "X-RateLimit-Remaining", str(max(0, settings.API_RATE_LIMIT_DEFAULT_RPM - 1))
            )
    elapsed = time.perf_counter() - started
    try:
        from app.observability.metrics import route_class

        klass = route_class(request.url.path)
    except Exception:
        klass = "other"
    HTTP_REQUESTS.labels(
        method=request.method, route_class=klass, status_class=f"{status // 100}xx"
    ).inc()
    HTTP_LATENCY.labels(method=request.method, route_class=klass).observe(elapsed)
    if status >= 500:
        HTTP_FAILURES.labels(method=request.method, route_class=klass).inc()
    return response


@app.middleware("http")
async def security_headers(request, call_next):
    """Attach browser hardening headers + per-request CSP nonce (set once)."""
    nonce = _secrets.token_urlsafe(24)
    request.state.csp_nonce = nonce
    csp = _SECURITY_HEADERS["Content-Security-Policy"]
    if settings.CSP_NONCE_ENABLED:
        csp = csp.replace("script-src 'self';", f"script-src 'self' 'nonce-{nonce}';", 1)
        csp = csp.replace("style-src 'self';", f"style-src 'self' 'nonce-{nonce}';", 1)
    header_name = (
        "Content-Security-Policy-Report-Only"
        if settings.CSP_REPORT_ONLY
        else "Content-Security-Policy"
    )
    response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        if name == "Content-Security-Policy":
            continue
        response.headers.setdefault(name, value)
    response.headers.setdefault(header_name, csp)
    # no shared cache with a per-response nonce
    if settings.CSP_NONCE_ENABLED:
        response.headers.setdefault("Cache-Control", "no-store")
    secure_request = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    if settings.is_production and secure_request:
        response.headers.setdefault("Strict-Transport-Security", _HSTS_VALUE)
    return response


@app.get("/metrics", include_in_schema=False)
async def metrics_endpoint(request: Request):
    """Prometheus metrics; auth-gated by default, no identity labels."""
    from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

    if not settings.METRICS_ENABLED:
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    if settings.METRICS_REQUIRE_AUTH:
        token = settings.METRICS_AUTH_TOKEN
        supplied = request.headers.get("x-metrics-token", "")
        if not token or not _secrets.compare_digest(token, supplied):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
    return Response(content=generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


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
app.include_router(agents_router, prefix="/api/v1")
app.include_router(voice_router, prefix="/api/v1")

# Server-rendered HTMX surface. It authenticates from a signed cookie and
# enforces CSRF on every state-changing request; see app/web.py.
app.include_router(enterprise_router)
app.include_router(web_router)
