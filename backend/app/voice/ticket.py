"""Voice ticket issuance and atomic single-use redemption (P6.4)."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import Principal
from app.models import VoiceConnectionTicket, VoiceSession
from app.voice.session import get_owned_session

VOICE_TICKET_TTL_SECONDS = getattr(settings, "VOICE_TICKET_TTL_SECONDS", 30)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def issue_ticket(
    session: AsyncSession, principal: Principal, *, voice_session_id: uuid.UUID
) -> tuple[str, datetime]:
    """Issue an opaque, short-lived ticket bound to Principal + voice session."""
    voice = await get_owned_session(session, voice_session_id, principal.tenant_id)
    if voice.status in {"completed", "failed", "cancelled"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="voice session is closed")

    token = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(seconds=VOICE_TICKET_TTL_SECONDS)
    row = VoiceConnectionTicket(
        token_hash=_hash(token),
        tenant_id=principal.tenant_id,
        actor_id=principal.user_id,
        voice_session_id=voice.id,
        conversation_id=voice.conversation_id,
        expires_at=expires,
    )
    session.add(row)
    await session.commit()
    return token, expires


async def consume_ticket(
    session: AsyncSession,
    token: str,
    *,
    expected_tenant: uuid.UUID | None = None,
    expected_session: uuid.UUID | None = None,
) -> VoiceConnectionTicket:
    """Atomically redeem a ticket once. Expired/replayed/forged tickets are rejected."""
    row = (
        await session.execute(
            select(VoiceConnectionTicket)
            .where(VoiceConnectionTicket.token_hash == _hash(token))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid voice ticket")
    now = datetime.now(UTC)
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    consumed = row.consumed_at
    if consumed is not None and consumed.tzinfo is None:
        consumed = consumed.replace(tzinfo=UTC)
    if expires < now or consumed is not None or row.revoked:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="voice ticket unavailable"
        )
    if expected_tenant is not None and row.tenant_id != expected_tenant:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="voice ticket tenant mismatch"
        )
    if expected_session is not None and row.voice_session_id != expected_session:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="voice ticket session mismatch"
        )

    voice = await session.get(VoiceSession, row.voice_session_id)
    if voice is None or voice.tenant_id != row.tenant_id or voice.actor_id != row.actor_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="voice ticket identity mismatch"
        )

    row.attempts += 1
    row.consumed_at = now
    await session.commit()
    return row


__all__ = ["issue_ticket", "consume_ticket", "VOICE_TICKET_TTL_SECONDS"]
