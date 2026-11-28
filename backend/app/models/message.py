"""Message model for conversation history."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class MessageContentType(str):
    """Message content types."""

    TEXT = "text"
    AUDIO = "audio"
    IMAGE = "image"
    VIDEO = "video"
    DOCUMENT = "document"


class MessageSenderType(str):
    """Message sender types.

    ``CUSTOMER`` and ``AGENT`` are humans, ``AI`` is the assistant, ``SYSTEM``
    is the application, and ``SUPERVISOR`` is a human acting in a supervisory
    role. The origin is stored so an audit can tell an AI answer from a human
    one even when the text is identical.
    """

    CUSTOMER = "customer"
    USER = "customer"
    AGENT = "agent"
    SYSTEM = "system"
    BOT = "ai"
    AI = "ai"
    SUPERVISOR = "supervisor"


class Message(Base):
    """Message model for storing conversation messages."""

    __tablename__ = "messages"

    __table_args__ = (Index("ix_messages_conversation_time", "conversation_id", "timestamp"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id"), nullable=False
    )
    sender_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )

    # Sender info
    sender_type: Mapped[str] = mapped_column(String(20), nullable=False)  # user, agent, system, bot

    # Content
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(String(20), default=MessageContentType.TEXT)

    # Language support
    language: Mapped[str] = mapped_column(String(10), default="ar")  # 'ar', 'en'

    # Arabic-specific fields
    arabic_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    english_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Timestamps
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    # Transcription fields (for voice messages)
    is_transcribed: Mapped[bool] = mapped_column(Boolean, default=False)
    transcription_confidence: Mapped[float | None] = mapped_column(nullable=True)
    transcription_source: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # AI processing
    ai_used: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ai_response_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Routing
    channel: Mapped[str] = mapped_column(String(50), default="chat")  # voice, chat, email, etc.

    # Metadata
    custom_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)
    tags: Mapped[list] = mapped_column(JSON, default=list)

    # Relationships
    conversation = relationship("Conversation", back_populates="messages")
    sender = relationship(
        "User",
        primaryjoin="Message.sender_id == User.id",
        foreign_keys=[sender_id],
        back_populates="sent_messages",
    )

    def to_dict(self) -> dict:
        """Convert model to dictionary for API response."""
        result = {}
        for key, value in self.__dict__.items():
            if not key.startswith("_"):
                if key == "custom_metadata":
                    # Rename back to 'metadata' for API consistency
                    result["metadata"] = value
                elif hasattr(value, "isoformat"):
                    result[key] = value.isoformat()
                elif key == "id":
                    result[key] = str(value)
                else:
                    result[key] = value
        return result
