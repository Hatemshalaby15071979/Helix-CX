"""Optional raw-audio persistence for voice sessions (G7).

Storage is off by default. When enabled, each session gets one server-named
file under ``VOICE_AUDIO_STORAGE_DIR`` and a tenant-owned artifact row that
the retention worker can find. No client-supplied path is ever used.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import AudioArtifactState, VoiceAudioArtifact


def storage_root(root: str | Path | None = None) -> Path:
    """Resolve and validate the configured storage root."""
    value = str(root if root is not None else settings.voice_audio_root()).strip()
    if not value or not Path(value).is_absolute():
        raise ValueError(
            "VOICE_AUDIO_STORAGE_DIR (or VOICE_AUDIO_STORAGE_ROOT) must be an "
            "absolute path when audio storage is on"
        )
    return Path(value).resolve()


def artifact_path(root: str | Path | None, storage_key: str) -> Path:
    """Resolve a server-generated key and refuse escapes from the root."""
    base = storage_root(root)
    path = (base / storage_key).resolve()
    if not path.is_relative_to(base):
        raise ValueError("audio artifact key escapes the storage root")
    return path


def _append(path: Path, audio: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as handle:
        handle.write(audio)


def unlink_artifact(root: str | Path | None, storage_key: str) -> None:
    path = artifact_path(root, storage_key)
    path.unlink(missing_ok=True)


async def store_audio_frame(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID,
    audio: bytes,
    root: str | Path | None = None,
) -> None:
    """Append one frame to the session's audio file and register it.

    Must be called on a session whose tenant context is already set, so the
    artifact insert is protected by RLS in PostgreSQL deployments.
    """
    if not settings.VOICE_STORE_AUDIO:
        return
    base = storage_root(root)
    row = (
        await session.execute(
            select(VoiceAudioArtifact).where(
                VoiceAudioArtifact.tenant_id == tenant_id,
                VoiceAudioArtifact.session_id == session_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = VoiceAudioArtifact(
            tenant_id=tenant_id,
            session_id=session_id,
            storage_key=f"{tenant_id}/{session_id}.pcm",
            state=AudioArtifactState.PENDING,
        )
        session.add(row)
        await session.flush()
        await asyncio.to_thread(_append, artifact_path(base, row.storage_key), audio)
        row.state = AudioArtifactState.READY
        await session.commit()
        return

    await asyncio.to_thread(_append, artifact_path(base, row.storage_key), audio)
    row.state = AudioArtifactState.READY
    await session.commit()


__all__ = ["artifact_path", "storage_root", "store_audio_frame", "unlink_artifact"]
