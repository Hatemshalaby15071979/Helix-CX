"""Voice-to-agent orchestration (P5.6).

A finalized, security-scanned transcript enters the existing Supervisor graph.
Voice never reimplements CRM/RAG/approval logic.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.checkpointer import get_checkpoint_manager
from app.agents.context import AgentExecutionContext, thread_id_for
from app.agents.multi_agent_graph import run_multi_agent
from app.core.deps import Principal
from app.voice.stt import FinalTranscript


@dataclass(frozen=True)
class VoiceAnswer:
    text: str
    status: str
    language: str
    turn_id: uuid.UUID


async def handle_final_transcript(
    session: AsyncSession,
    principal: Principal,
    *,
    conversation_id: uuid.UUID,
    transcript: FinalTranscript,
    turn_index: int = 0,
) -> VoiceAnswer:
    """Run one finalized voice turn through the governed multi-agent system."""
    if transcript.injection_blocked:
        # Never let injected speech become instructions or trigger tools.
        return VoiceAnswer("", "refused", transcript.language, transcript.turn_id)

    try:
        manager = get_checkpoint_manager()
    except RuntimeError:
        return VoiceAnswer("", "error", transcript.language, transcript.turn_id)
    if manager is None:
        return VoiceAnswer("", "error", transcript.language, transcript.turn_id)

    ctx = AgentExecutionContext(
        principal=principal,
        conversation_id=conversation_id,
        execution_thread=thread_id_for(principal.tenant_id, conversation_id, turn_index),
        turn_index=turn_index,
    )
    out = await run_multi_agent(
        ctx, session, transcript.text, manager.checkpointer
    )
    response = out.get("final_response") or {}
    text = str(response.get("text", ""))[:4000]
    return VoiceAnswer(
        text=text,
        status=str(response.get("status", "refused")),
        language=str(response.get("language", transcript.language)),
        turn_id=transcript.turn_id,
    )


__all__ = ["VoiceAnswer", "handle_final_transcript"]
