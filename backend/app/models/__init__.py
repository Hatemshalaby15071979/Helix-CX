"""Database models package."""

from app.db import Base
from app.models.approval import Approval
from app.models.audit_event import AuditEvent
from app.models.auth_token import RefreshToken
from app.models.consent_record import ConsentRecord, ConsentStatus
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.document import Document, DocumentChunk, IngestionStatus
from app.models.dsr_request import DsrKind, DsrRequest, DsrStatus
from app.models.embedding_model import EmbeddingModel
from app.models.interaction import Interaction
from app.models.message import Message
from app.models.resume_dispatch import DispatchStatus, ResumeDispatch
from app.models.retention_run import RetentionRun, RetentionRunStatus, RetentionRunTenant
from app.models.role import Permission, Role, UserRole, permission_roles_table
from app.models.support_case import CasePriority, CaseStatus, SupportCase
from app.models.tenant import Tenant
from app.models.user import User
from app.models.voice_audio_artifact import AudioArtifactState, VoiceAudioArtifact
from app.models.voice_session import VoiceSession, VoiceSessionStatus, can_transition
from app.models.voice_ticket import VoiceConnectionTicket

__all__ = [
    "Base",
    "Tenant",
    "User",
    "RefreshToken",
    "Role",
    "Permission",
    "UserRole",
    "permission_roles_table",
    "Customer",
    "Document",
    "DocumentChunk",
    "IngestionStatus",
    "EmbeddingModel",
    "Conversation",
    "Message",
    "Approval",
    "ConsentRecord",
    "ConsentStatus",
    "DsrRequest",
    "DsrKind",
    "DsrStatus",
    "ResumeDispatch",
    "DispatchStatus",
    "RetentionRun",
    "RetentionRunStatus",
    "RetentionRunTenant",
    "AuditEvent",
    "Interaction",
    "SupportCase",
    "CaseStatus",
    "CasePriority",
    "VoiceSession",
    "VoiceSessionStatus",
    "can_transition",
    "VoiceAudioArtifact",
    "AudioArtifactState",
    "VoiceConnectionTicket",
]
