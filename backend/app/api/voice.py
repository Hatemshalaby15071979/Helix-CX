"""Authenticated real-time voice endpoints (P5.3).

JWT is supplied in the WebSocket handshake Authorization header — never in
payload messages. Tenant/conversation/actor are derived from the trusted
Principal, never from audio or model output.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import Principal, require
from app.core.permissions import Permission
from app.core.security import TokenError, TokenType, decode_token
from app.db import AsyncSessionLocal, get_session
from app.models import Tenant, User
from app.models.voice_session import VoiceSessionStatus
from app.voice.audio_store import store_audio_frame
from app.voice.orchestrator import handle_final_transcript
from app.voice.providers import (
    AudioFrame,
    VoiceError,
    VoiceProviderError,
    build_stt_provider,
    build_tts_provider,
)
from app.voice.session import (
    begin_turn,
    create_session,
    get_owned_session,
    request_cancellation,
    transition,
)
from app.voice.stt import STTService
from app.voice.tts import TTSService

voice_router = APIRouter(prefix="/voice")


class VoiceSessionCreate(BaseModel):
    conversation_id: uuid.UUID
    language: str = Field(default="ar", pattern="^(ar|en)$")


class VoiceTicketRequest(BaseModel):
    voice_session_id: uuid.UUID


class VoiceTicketResponse(BaseModel):
    ticket: str
    expires_at: datetime
    session_id: uuid.UUID


class VoiceSessionRead(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    status: str
    language: str
    current_turn: int
    stt_provider: str
    tts_provider: str
    created_at: datetime


def _read(row) -> VoiceSessionRead:
    return VoiceSessionRead(
        id=row.id,
        conversation_id=row.conversation_id,
        status=row.status,
        language=row.language,
        current_turn=row.current_turn,
        stt_provider=row.stt_provider,
        tts_provider=row.tts_provider,
        created_at=row.started_at,
    )


@voice_router.post(
    "/sessions", response_model=VoiceSessionRead, status_code=status.HTTP_201_CREATED
)
async def create_voice_session(
    payload: VoiceSessionCreate,
    principal: Principal = Depends(require(Permission.CONVERSATION_WRITE)),
    session: AsyncSession = Depends(get_session),
):
    if not settings.VOICE_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="voice is disabled"
        )
    row = await create_session(
        session, principal, conversation_id=payload.conversation_id, language=payload.language
    )
    return _read(row)


@voice_router.get("/sessions/{session_id}", response_model=VoiceSessionRead)
async def get_voice_session(
    session_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CONVERSATION_READ)),
    session: AsyncSession = Depends(get_session),
):
    row = await get_owned_session(session, session_id, principal.tenant_id)
    return _read(row)


async def _authenticate_websocket(websocket: WebSocket, session: AsyncSession) -> Principal:
    """Build a trusted Principal from a handshake ticket or bearer token."""
    ticket = websocket.query_params.get("ticket")
    if ticket:
        from app.voice.ticket import consume_ticket

        redeemed = await consume_ticket(
            session, ticket, expected_session=uuid.UUID(websocket.path_params.get("session_id", ""))
        )
        # RLS: users is tenant-scoped; set the ticket's tenant before reading it.
        from app.db.tenant_context import set_tenant_context

        await set_tenant_context(session, str(redeemed.tenant_id))
        user = await session.get(User, redeemed.actor_id)
        if user is None or not user.is_active or user.tenant_id != redeemed.tenant_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid ticket principal"
            )
        tenant = await session.get(Tenant, redeemed.tenant_id)
        if tenant is None or not tenant.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant inactive")
        return Principal(
            user=user, tenant_id=redeemed.tenant_id, roles=tuple(user.active_role_names)
        )

    header = websocket.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing bearer token")
    token = header.split(" ", 1)[1].strip()
    try:
        payload = decode_token(token, expected_type=TokenType.ACCESS)
        user_id = uuid.UUID(payload.sub)
        tenant_id = uuid.UUID(payload.tenant_id)
    except (TokenError, ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token"
        ) from exc

    # RLS: users is tenant-scoped; set the token's tenant before reading it.
    from app.db.tenant_context import set_tenant_context

    await set_tenant_context(session, str(tenant_id))

    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or not user.is_active or user.tenant_id != tenant_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid principal")
    if payload.token_version != user.token_version:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="stale token")
    tenant = (
        await session.execute(select(Tenant).where(Tenant.id == tenant_id))
    ).scalar_one_or_none()
    if tenant is None or not tenant.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="tenant inactive")

    return Principal(user=user, tenant_id=tenant_id, roles=tuple(user.active_role_names))


@voice_router.post("/connection-ticket", response_model=VoiceTicketResponse)
async def issue_voice_ticket(
    payload: VoiceTicketRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """Issue a short-lived single-use WS ticket over authenticated HTTPS."""
    from app.voice.ticket import issue_ticket
    from app.web import current_principal

    principal = await current_principal(request, session)
    token, expires = await issue_ticket(
        session, principal, voice_session_id=payload.voice_session_id
    )
    return VoiceTicketResponse(
        ticket=token, expires_at=expires, session_id=payload.voice_session_id
    )


@voice_router.websocket("/sessions/{session_id}/audio")
async def voice_audio_stream(websocket: WebSocket, session_id: uuid.UUID):
    if not settings.VOICE_ENABLED:
        await websocket.close(code=1008, reason="voice disabled")
        return

    # Origin validation: reject cross-site WebSocket handshakes. Allowed origins
    # come from validated application config, never from the client message.
    origin = websocket.headers.get("origin", "")
    if origin:
        from urllib.parse import urlparse

        host = (urlparse(origin).netloc or "").lower()
        allowed = {(urlparse(o).netloc or "").lower() for o in settings.BACKEND_CORS_ORIGINS}
        local_prefixes = ("localhost:", "127.0.0.1:", "[::1]:")
        dev_local = host in {"localhost", "127.0.0.1", "::1"} or host.startswith(local_prefixes)
        if host not in allowed and not dev_local and settings.is_production:
            await websocket.close(code=1008, reason="origin not allowed")
            return
    await websocket.accept()
    async with AsyncSessionLocal() as session:
        try:
            principal = await _authenticate_websocket(websocket, session)
        except HTTPException:
            await websocket.send_json({"type": "error", "code": "unauthorized"})
            await websocket.close(code=1008, reason="unauthorized")
            return

        row = await get_owned_session(session, session_id, principal.tenant_id)
        if row.status in VoiceSessionStatus.TERMINAL:
            await websocket.send_json({"type": "error", "code": "session_closed"})
            await websocket.close(code=1008, reason="session closed")
            return

        try:
            stt_provider = build_stt_provider()
            tts_provider = build_tts_provider()
        except VoiceError:
            await websocket.send_json({"type": "error", "code": "provider_not_configured"})
            await websocket.close(code=1011, reason="provider not configured")
            return

        stt = STTService(stt_provider)
        tts = TTSService(tts_provider)
        await transition(session, row, VoiceSessionStatus.CONNECTED)
        await transition(session, row, VoiceSessionStatus.LISTENING)
        from app.observability.voice_metrics import VOICE_ACTIVE, VOICE_EVENTS

        VOICE_ACTIVE.inc()
        await websocket.send_json(
            {"type": "status", "status": row.status, "turn": row.current_turn}
        )

        started = time.monotonic()
        force_final = False
        seq = 0
        frame_times: list[float] = []
        total_bytes = 0
        try:
            while True:
                if time.monotonic() - started > settings.VOICE_SESSION_TIMEOUT_SECONDS:
                    VOICE_EVENTS.labels(event="session_timeout").inc()
                    await websocket.send_json({"type": "error", "code": "session_timeout"})
                    break
                message = await asyncio.wait_for(
                    websocket.receive(), timeout=settings.VOICE_IDLE_TIMEOUT_SECONDS
                )
                if message["type"] == "websocket.disconnect":
                    break

                if message.get("text") is not None:
                    try:
                        control = json.loads(message["text"])
                    except (ValueError, TypeError):
                        await websocket.send_json({"type": "error", "code": "invalid_message"})
                        continue
                    ctype = control.get("type")
                    if ctype == "cancel":
                        VOICE_EVENTS.labels(event="barge_in").inc()
                        await request_cancellation(session, row)
                        await tts.cancel(row.generation_id)
                        await stt.cancel()
                        await transition(session, row, VoiceSessionStatus.INTERRUPTED)
                        await websocket.send_json(
                            {"type": "status", "status": "interrupted", "turn": row.current_turn}
                        )
                        await transition(session, row, VoiceSessionStatus.LISTENING)
                        await begin_turn(session, row)
                    elif ctype == "finalize":
                        # Provider-managed VAD can signal end-of-turn explicitly.
                        force_final = True
                    elif ctype == "end":
                        await transition(
                            session, row, VoiceSessionStatus.COMPLETED, reason="client_end"
                        )
                        break
                    else:
                        await websocket.send_json({"type": "error", "code": "unknown_control"})
                    continue

                audio = message.get("bytes")
                if not audio:
                    continue
                if len(audio) > settings.VOICE_MAX_AUDIO_BYTES:
                    await websocket.send_json({"type": "error", "code": "audio_too_large"})
                    continue
                total_bytes += len(audio)
                if total_bytes > settings.VOICE_MAX_AUDIO_BYTES * 60:
                    await websocket.send_json({"type": "error", "code": "audio_limit_exceeded"})
                    break

                now = time.monotonic()
                frame_times = [t for t in frame_times if now - t < 1.0]
                frame_times.append(now)
                if len(frame_times) > 100:
                    await websocket.send_json({"type": "error", "code": "rate_limited"})
                    continue

                await store_audio_frame(
                    session,
                    tenant_id=principal.tenant_id,
                    session_id=row.id,
                    audio=audio,
                )

                seq += 1
                frame = AudioFrame(seq=seq, data=audio, timestamp_ms=int((now - started) * 1000))
                events, decision = await stt.push(frame)
                for event in events:
                    if event.kind == "partial":
                        await websocket.send_json(
                            {
                                "type": "partial",
                                "text": event.text[:4000],
                                "turn_id": str(event.turn_id),
                            }
                        )

                if decision.end_of_turn or force_final:
                    force_final = False
                    await transition(session, row, VoiceSessionStatus.TRANSCRIBING)
                    final = await stt.finalize(row.turn_id, language=row.language)
                    if final is None:
                        await transition(session, row, VoiceSessionStatus.LISTENING)
                        continue
                    await websocket.send_json(
                        {
                            "type": "final",
                            "text": final.text,
                            "language": final.language,
                            "turn_id": str(final.turn_id),
                            "status": final.detail or "ok",
                        }
                    )
                    await transition(session, row, VoiceSessionStatus.PROCESSING)
                    answer = await handle_final_transcript(
                        session,
                        principal,
                        conversation_id=row.conversation_id,
                        transcript=final,
                        turn_index=row.current_turn,
                    )
                    await transition(session, row, VoiceSessionStatus.RESPONDING)
                    generation_id = row.generation_id
                    if answer.text:
                        try:
                            async for chunk in tts.stream(
                                answer.text,
                                language=answer.language,
                                voice=settings.VOICE_TTS_VOICE,
                                generation_id=generation_id,
                                is_current=lambda gid=generation_id: (
                                    row.generation_id == gid and not row.cancellation_requested
                                ),
                            ):
                                await websocket.send_bytes(chunk)
                        except VoiceProviderError:
                            await websocket.send_json(
                                {
                                    "type": "text_fallback",
                                    "code": "tts_unavailable",
                                    "message": "Audio unavailable; response shown as text.",
                                    "text": answer.text,
                                }
                            )
                    await websocket.send_json(
                        {
                            "type": "status",
                            "status": answer.status,
                            "turn": row.current_turn,
                            "generation_id": str(generation_id),
                        }
                    )
                    await transition(session, row, VoiceSessionStatus.LISTENING)
                    await begin_turn(session, row)
        except TimeoutError:
            VOICE_EVENTS.labels(event="idle_timeout").inc()
            await websocket.send_json({"type": "error", "code": "idle_timeout"})
            await transition(session, row, VoiceSessionStatus.COMPLETED, reason="idle_timeout")
        except WebSocketDisconnect:
            if row.status not in VoiceSessionStatus.TERMINAL:
                await transition(session, row, VoiceSessionStatus.CANCELLED, reason="disconnect")
        except Exception:  # noqa: BLE001 - stable code only
            await websocket.send_json({"type": "error", "code": "voice_processing_failed"})
            if row.status not in VoiceSessionStatus.TERMINAL:
                await transition(
                    session, row, VoiceSessionStatus.FAILED, error_code="voice_processing_failed"
                )
        finally:
            VOICE_ACTIVE.dec()
            await stt.cancel()
            await websocket.close()
