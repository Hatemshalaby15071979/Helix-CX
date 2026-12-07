"""Server-rendered HTMX surface.

Every control the templates advertise resolves here, against the authenticated
caller's tenant. Three properties hold on this surface as on the JSON API:

* identity comes from a signed cookie, never from a form field;
* every state-changing request carries a CSRF token that must match the
  double-submit cookie, compared in constant time;
* output is rendered by Jinja with autoescaping on, and no endpoint interpolates
  a raw query or form value into HTML.

A page request without a session redirects to the sign-in page; an HTMX
fragment request without one returns 401 with ``HX-Redirect`` so the browser
navigates instead of swapping an error into the page.
"""

from __future__ import annotations

import hmac
import secrets
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.knowledge import get_embedder
from app.core.config import settings
from app.core.deps import Principal
from app.core.permissions import Permission
from app.core.security import TokenError, TokenType, create_access_token, decode_token
from app.db import get_session
from app.models import Conversation, Customer, Tenant, User
from app.schemas.customer import CustomerCreate
from app.services.authentication import (
    AccountLockedError,
    AuthenticationError,
    TenantSelectionRequiredError,
    authenticate_user,
)
from app.services.customers import DuplicateCustomerError, create_customer
from app.services.embeddings import EmbeddingError
from app.services.extraction import FileTooLargeError, UnsupportedFormatError
from app.services.ingestion import ingest_document
from app.services.retrieval import retrieve
from app.services.throttling import RedisUnavailableError, ThrottleError, resolve_client_ip
from app.services.tool_registry import tool_definitions

CSRF_COOKIE = "csrf_token"
CSRF_FIELD = "csrf_token"
CSRF_HEADER = "x-csrf-token"
SESSION_COOKIE = "helix_session"
SESSION_MAX_AGE = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60

jinja_env = Environment(
    loader=FileSystemLoader(str(Path(__file__).resolve().parent.parent / "templates")),
    autoescape=select_autoescape(["html", "xml"]),
    # Python 3.14's tuple hashing conflicts with Jinja's LRU cache.
    cache_size=0,
)
templates = Jinja2Templates(env=jinja_env)

web_router = APIRouter()

_UNAUTHENTICATED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED, detail="Sign in required"
)


# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def tokens_match(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode(), right.encode())


async def require_csrf(request: Request) -> None:
    """Reject a state-changing request whose token does not match the cookie."""
    cookie = request.cookies.get(CSRF_COOKIE, "")
    submitted = request.headers.get(CSRF_HEADER, "")
    if not submitted:
        form = await request.form()
        value = form.get(CSRF_FIELD, "")
        submitted = value if isinstance(value, str) else ""
    if not cookie or not submitted or not tokens_match(cookie, submitted):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="CSRF token missing or invalid"
        )


# ---------------------------------------------------------------------------
# Session and rendering
# ---------------------------------------------------------------------------


async def current_principal(request: Request, session: AsyncSession) -> Principal:
    """Resolve the signed-in caller from the session cookie."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise _UNAUTHENTICATED
    try:
        payload = decode_token(token, expected_type=TokenType.ACCESS)
    except TokenError as exc:
        raise _UNAUTHENTICATED from exc

    try:
        user_id = uuid.UUID(payload.sub)
        tenant_id = uuid.UUID(payload.tenant_id)
    except ValueError as exc:
        raise _UNAUTHENTICATED from exc

    # RLS: set the verified tenant context before the users SELECT, otherwise
    # the row is invisible under the least-privilege runtime role.
    from app.db.tenant_context import set_tenant_context

    await set_tenant_context(session, str(tenant_id))

    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise _UNAUTHENTICATED
    if user.tenant_id != tenant_id or payload.token_version != user.token_version:
        raise _UNAUTHENTICATED
    tenant = (
        await session.execute(select(Tenant).where(Tenant.id == tenant_id))
    ).scalar_one_or_none()
    if tenant is None or not tenant.is_active:
        raise _UNAUTHENTICATED

    return Principal(user=user, tenant_id=tenant_id, roles=tuple(user.active_role_names))


def _render(
    request: Request,
    template: str,
    context: dict[str, Any] | None = None,
    *,
    status_code: int = 200,
) -> HTMLResponse:
    """Render with a CSRF token in the context and cookie."""
    from app.i18n import dir_for, normalize_language, translate

    token = request.cookies.get(CSRF_COOKIE) or new_csrf_token()
    lang = normalize_language(request.cookies.get("helix_lang"))
    ctx = context or {}
    principal = ctx.get("principal")
    roles = tuple(getattr(principal, "roles", ()) or ())
    payload = {
        "csrf_token": token,
        "csp_nonce": getattr(request.state, "csp_nonce", ""),
        "lang": lang,
        "dir": dir_for(lang),
        "t": lambda key: translate(key, lang),
        "can_admin": bool({"admin", "superadmin"} & set(roles)),
        **ctx,
    }
    response = templates.TemplateResponse(request, template, payload, status_code=status_code)
    if request.cookies.get(CSRF_COOKIE) != token:
        response.set_cookie(
            CSRF_COOKIE,
            token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=settings.ENVIRONMENT == "production",
        )
    return response


def _redirect_to_login() -> RedirectResponse:
    return RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)


def _fragment_unauthorised() -> Response:
    response = HTMLResponse("", status_code=status.HTTP_401_UNAUTHORIZED)
    response.headers["HX-Redirect"] = "/login"
    return response


def _error(request: Request, message: str, *, status_code: int = 200) -> HTMLResponse:
    return _render(
        request, "fragments/form-error.html", {"message": message}, status_code=status_code
    )


def _text(form, name: str, *, max_length: int = 255) -> str | None:
    value = form.get(name)
    if not isinstance(value, str):
        return None
    value = value.strip()[:max_length]
    return value or None


# ---------------------------------------------------------------------------
# Sign-in
# ---------------------------------------------------------------------------


@web_router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> Response:
    if request.cookies.get(SESSION_COOKIE):
        return RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    return _render(request, "login.html", {"error": None})


@web_router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    _: None = Depends(require_csrf),
    session: AsyncSession = Depends(get_session),
) -> Response:
    form = await request.form()
    email = _text(form, "email") or ""
    password = form.get("password")
    tenant = _text(form, "tenant")
    if not email or not isinstance(password, str) or not password:
        return _render(
            request, "login.html", {"error": "أدخل البريد وكلمة المرور"}, status_code=200
        )

    client_ip = resolve_client_ip(request)
    try:
        user = await authenticate_user(
            session, email=email, password=password, tenant=tenant, ip=client_ip
        )
    except AccountLockedError:
        return _render(request, "login.html", {"error": "الحساب مقفل مؤقتًا بعد محاولات فاشلة"})
    except TenantSelectionRequiredError:
        return _render(
            request, "login.html", {"error": "هذا البريد موجود في أكثر من مؤسسة؛ أدخل النطاق"}
        )
    except ThrottleError:
        return _render(
            request, "login.html", {"error": "محاولات كثيرة؛ حاول مرة أخرى لاحقًا"}, status_code=429
        )
    except RedisUnavailableError:
        return _render(
            request,
            "login.html",
            {"error": "تسجيل الدخول غير متاح مؤقتًا؛ حاول لاحقًا"},
            status_code=503,
        )
    except AuthenticationError:
        return _render(
            request, "login.html", {"error": "البريد الإلكتروني أو كلمة المرور غير صحيحة"}
        )

    token = create_access_token(
        user_id=user.id,
        tenant_id=user.tenant_id,
        token_version=user.token_version,
        roles=user.active_role_names,
    )
    response = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.ENVIRONMENT == "production",
    )
    # Rotate the CSRF secret on privilege change.
    response.set_cookie(
        CSRF_COOKIE,
        new_csrf_token(),
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.ENVIRONMENT == "production",
    )
    return response


@web_router.post("/logout")
async def logout(_: None = Depends(require_csrf)) -> Response:
    response = RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(SESSION_COOKIE)
    response.delete_cookie(CSRF_COOKIE)
    return response


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


@web_router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    try:
        principal = await current_principal(request, session)
    except HTTPException:
        return _redirect_to_login()

    conversations = (
        (
            await session.execute(
                select(Conversation)
                .where(Conversation.tenant_id == principal.tenant_id)
                .order_by(Conversation.started_at.desc())
                .limit(5)
            )
        )
        .scalars()
        .all()
    )
    return _render(
        request,
        "index.html",
        {"principal": principal, "conversations": conversations},
    )


@web_router.get("/customers", response_class=HTMLResponse)
async def customers_page(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Response:
    try:
        principal = await current_principal(request, session)
    except HTTPException:
        return _redirect_to_login()
    return _render(request, "customers.html", {"principal": principal})


@web_router.get("/customers/list", response_class=HTMLResponse)
async def customers_list(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Response:
    try:
        principal = await current_principal(request, session)
    except HTTPException:
        return _fragment_unauthorised()

    customers = (
        (
            await session.execute(
                select(Customer)
                .where(Customer.tenant_id == principal.tenant_id)
                .order_by(Customer.created_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
    return _render(request, "fragments/customers-table.html", {"customers": customers})


@web_router.get("/customers/new", response_class=HTMLResponse)
async def new_customer_modal(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Response:
    try:
        await current_principal(request, session)
    except HTTPException:
        return _fragment_unauthorised()
    return _render(request, "modals/new-customer.html", {})


@web_router.post("/customers/create", response_class=HTMLResponse)
async def create_customer_html(
    request: Request,
    _: None = Depends(require_csrf),
    session: AsyncSession = Depends(get_session),
) -> Response:
    try:
        principal = await current_principal(request, session)
    except HTTPException:
        return _fragment_unauthorised()
    if not principal.can(Permission.CUSTOMER_WRITE):
        return _error(request, "لا تملك صلاحية إنشاء عميل", status_code=403)

    form = await request.form()
    notes = _text(form, "notes", max_length=2000)
    try:
        payload = CustomerCreate(
            name=_text(form, "name"),
            business_name=_text(form, "business_name"),
            email=_text(form, "email"),
            phone=_text(form, "phone"),
            customer_type=_text(form, "customer_type") or "individual",
            custom_metadata={"notes": notes} if notes else {},
        )
    except ValueError:
        return _error(request, "تحقق من الحقول: البريد الإلكتروني غير صالح أو القيمة طويلة")

    try:
        customer = await create_customer(session, tenant_id=principal.tenant_id, payload=payload)
    except DuplicateCustomerError:
        return _error(request, "يوجد عميل بهذا الاسم التجاري بالفعل")

    return _render(
        request,
        "fragments/customer-success.html",
        {"message": f"تم حفظ العميل {customer.name or customer.business_name or ''}".strip()},
    )


@web_router.get("/customers/{customer_id}", response_class=HTMLResponse)
async def customer_detail(
    customer_id: uuid.UUID, request: Request, session: AsyncSession = Depends(get_session)
) -> Response:
    try:
        principal = await current_principal(request, session)
    except HTTPException:
        return _fragment_unauthorised()

    customer = (
        await session.execute(
            select(Customer).where(
                Customer.id == customer_id, Customer.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if customer is None:
        return _error(request, "العميل غير موجود", status_code=404)
    return _render(request, "fragments/customer-detail.html", {"customer": customer})


@web_router.get("/knowledge", response_class=HTMLResponse)
async def knowledge_page(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Response:
    try:
        principal = await current_principal(request, session)
    except HTTPException:
        return _redirect_to_login()
    return _render(request, "knowledge.html", {"principal": principal})


@web_router.get("/knowledge/new", response_class=HTMLResponse)
async def new_document_modal(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Response:
    try:
        await current_principal(request, session)
    except HTTPException:
        return _fragment_unauthorised()
    return _render(request, "modals/new-document.html", {})


@web_router.get("/knowledge/search", response_class=HTMLResponse)
async def knowledge_search_html(
    request: Request,
    query: str = "",
    session: AsyncSession = Depends(get_session),
    embedder=Depends(get_embedder),
) -> Response:
    try:
        principal = await current_principal(request, session)
    except HTTPException:
        return _fragment_unauthorised()

    query = query.strip()[:500]
    if not query:
        return _render(request, "fragments/knowledge-search.html", {"query": "", "hits": []})

    try:
        result = await retrieve(
            session,
            tenant_id=principal.tenant_id,
            query=query,
            embedder=embedder,
            top_k=8,
        )
    except EmbeddingError:
        return _error(request, "خدمة التضمين غير متاحة الآن؛ تعذّر البحث")
    except Exception:  # noqa: BLE001 - reported, not swallowed
        return _error(request, "تعذّر إكمال البحث")

    return _render(
        request,
        "fragments/knowledge-search.html",
        {"query": query, "hits": result.chunks},
    )


@web_router.post("/knowledge/upload", response_class=HTMLResponse)
async def upload_document_html(
    request: Request,
    _: None = Depends(require_csrf),
    session: AsyncSession = Depends(get_session),
    embedder=Depends(get_embedder),
) -> Response:
    try:
        principal = await current_principal(request, session)
    except HTTPException:
        return _fragment_unauthorised()
    if not principal.can(Permission.DOCUMENT_WRITE):
        return _error(request, "لا تملك صلاحية رفع مستند", status_code=403)

    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        return _error(request, "اختر ملفًا لرفعه")
    data = await upload.read()
    title = _text(form, "title")
    category = _text(form, "category", max_length=50)

    try:
        outcome = await ingest_document(
            session,
            tenant_id=principal.tenant_id,
            created_by=principal.user_id,
            filename=getattr(upload, "filename", None),
            data=data,
            title=title,
            categories=[category] if category else None,
            embedder=embedder,
        )
    except UnsupportedFormatError:
        return _error(request, "صيغة الملف غير مدعومة")
    except FileTooLargeError:
        return _error(request, "حجم الملف يتجاوز الحد المسموح")
    except EmbeddingError:
        return _error(request, "خدمة التضمين غير متاحة الآن؛ لم يُفهرس المستند")
    except Exception:  # noqa: BLE001 - reported, not swallowed
        return _error(request, "تعذّر رفع المستند")

    document = outcome.document
    message = "المستند موجود بالفعل ولم يُكرَّر" if outcome.duplicate else "تم رفع المستند بنجاح"
    return _render(
        request,
        "fragments/document-success.html",
        {"message": message, "title": document.title},
    )


@web_router.get("/tools", response_class=HTMLResponse)
async def tools_page(request: Request, session: AsyncSession = Depends(get_session)) -> Response:
    try:
        principal = await current_principal(request, session)
    except HTTPException:
        return _redirect_to_login()
    return _render(request, "tools.html", {"principal": principal, "tools": tool_definitions()})
