"""R12-B data-subject request tests.

A private in-memory SQLite engine per test. PostgreSQL-only behaviour (RLS
policy enforcement) is covered by the existing tenant-isolation suite; here the
service's own explicit ``tenant_id`` predicate is what must hold, so these tests
prove the CLI cannot cross tenants even without RLS.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.db import Base
from app.models import (
    Approval,
    AuditEvent,
    ConsentRecord,
    ConsentStatus,
    Conversation,
    Customer,
    DsrKind,
    DsrRequest,
    DsrStatus,
    Interaction,
    Message,
    SupportCase,
    Tenant,
    User,
    VoiceAudioArtifact,
    VoiceSession,
    VoiceSessionStatus,
)
from app.models.approval import ApprovalStatus
from app.services.dsr import REDACTION_MARKER, erase_subject, export_subject, record_consent

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


@pytest_asyncio.fixture
async def dsr_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_fk(dbapi_conn, _record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _seed(factory) -> dict[str, uuid.UUID]:
    """Two tenants, one subject each, with every category populated for A."""
    ids: dict[str, uuid.UUID] = {}
    async with factory() as session:
        for label in ("a", "b"):
            tenant = Tenant(
                name=f"Tenant {label.upper()}",
                domain=f"{label}-{uuid.uuid4().hex[:8]}@example.com",
                email=f"admin-{label}-{uuid.uuid4().hex[:8]}@example.com",
                is_active=True,
                settings={},
            )
            session.add(tenant)
            await session.flush()
            user = User(
                email=f"agent-{label}-{uuid.uuid4().hex[:8]}@example.com",
                full_name=f"Agent {label.upper()}",
                password_hash="placeholder",
                tenant_id=tenant.id,
                is_active=True,
                is_verified=True,
            )
            session.add(user)
            await session.flush()
            customer = Customer(
                tenant_id=tenant.id,
                name=f"Customer {label.upper()}",
                email=f"subject-{label}@example.com",
                phone="+201000000000",
                first_name="Subject",
                last_name=label.upper(),
                custom_metadata={"note": "personal"},
                tags=["vip"],
            )
            session.add(customer)
            await session.flush()
            ids[f"tenant_{label}"] = tenant.id
            ids[f"user_{label}"] = user.id
            ids[f"customer_{label}"] = customer.id
        await session.commit()

    # Category rows for tenant A only.
    async with factory() as session:
        conversation = Conversation(
            tenant_id=ids["tenant_a"],
            customer_id=ids["customer_a"],
            channel="chat",
            summary="private summary",
            context={"secret": "context"},
        )
        session.add(conversation)
        await session.flush()
        ids["conversation_a"] = conversation.id

        session.add(
            Message(
                conversation_id=conversation.id,
                sender_type="user",
                content="my private message",
                arabic_text="رسالة خاصة",
                english_text="private message",
                timestamp=NOW,
                custom_metadata={"k": "v"},
                tags=["t"],
            )
        )
        session.add(
            Approval(
                tenant_id=ids["tenant_a"],
                conversation_id=conversation.id,
                requester_id=ids["user_a"],
                action_type="refund",
                action_description="refund 100 EGP",
                action_details={"amount": 100},
                tool_parameters={"account": "123"},
                status=ApprovalStatus.APPROVED,
                approver_notes="looks fine",
            )
        )
        session.add(
            Interaction(
                tenant_id=ids["tenant_a"],
                agent_id=ids["user_a"],
                conversation_id=conversation.id,
                tool_name="crm.lookup",
                tool_parameters={"phone": "+201000000000"},
                result={"name": "Subject"},
                error_message="none",
            )
        )
        session.add(
            SupportCase(
                tenant_id=ids["tenant_a"],
                customer_id=ids["customer_a"],
                case_number="CASE-1",
                subject="billing issue",
                description="the customer was charged twice",
                resolution="refunded",
            )
        )
        voice = VoiceSession(
            tenant_id=ids["tenant_a"],
            conversation_id=conversation.id,
            actor_id=ids["user_a"],
            status=VoiceSessionStatus.COMPLETED,
            last_activity_at=NOW,
        )
        session.add(voice)
        await session.flush()
        ids["voice_session_a"] = voice.id
        session.add(
            VoiceAudioArtifact(
                tenant_id=ids["tenant_a"],
                session_id=voice.id,
                storage_key="tenant/a/call.wav",
            )
        )
        session.add(
            AuditEvent(
                tenant_id=ids["tenant_a"],
                actor_type="system",
                action="conversation.created",
                resource_type="conversation",
                resource_id=str(conversation.id),
                description="conversation opened",
                details={"phone": "+201000000000"},
                category="data",
                conversation_id=conversation.id,
                occurred_at=NOW,
            )
        )
        session.add(
            ConsentRecord(
                tenant_id=ids["tenant_a"],
                customer_id=ids["customer_a"],
                purpose="service-delivery",
                status=ConsentStatus.GRANTED,
                granted_at=NOW,
                source="seed",
            )
        )
        await session.commit()
    return ids


async def _export(factory, tenant_id, customer_id):
    async with factory() as session:
        return await export_subject(
            session, tenant_id=tenant_id, customer_id=customer_id, requested_by="pytest"
        )


async def _erase(factory, tenant_id, customer_id, apply=True):
    async with factory() as session:
        return await erase_subject(
            session,
            tenant_id=tenant_id,
            customer_id=customer_id,
            apply=apply,
            reason="test",
            requested_by="pytest",
        )


@pytest.mark.asyncio
async def test_export_contains_all_categories(dsr_factory):
    ids = await _seed(dsr_factory)
    result = await _export(dsr_factory, ids["tenant_a"], ids["customer_a"])

    assert result["status"] == DsrStatus.COMPLETED
    counts = result["counts"]
    for category in (
        "customer",
        "conversations",
        "messages",
        "approvals",
        "interactions",
        "support_cases",
        "voice_sessions",
        "voice_audio_artifacts",
        "audit_events",
        "consent_records",
    ):
        assert category in counts, category
        assert counts[category] >= 1, category

    body = result["body"]
    assert body["data"]["customer"]["email"] == "subject-a@example.com"
    assert body["data"]["messages"][0]["content"] == "my private message"
    assert body["data"]["messages"][0]["arabic_text"] == "رسالة خاصة"
    assert body["data"]["approvals"][0]["approver_notes"] == "looks fine"
    assert body["data"]["interactions"][0]["result"] == {"name": "Subject"}
    assert body["data"]["support_cases"][0]["resolution"] == "refunded"
    assert body["data"]["voice_audio_artifacts"][0]["storage_key"] == "tenant/a/call.wav"
    assert len(body["sha256"]) == 64

    async with dsr_factory() as session:
        ledger = (await session.execute(select(DsrRequest))).scalars().all()
    assert len(ledger) == 1
    assert ledger[0].kind == DsrKind.EXPORT


@pytest.mark.asyncio
async def test_erasure_leaves_no_original_text(dsr_factory):
    ids = await _seed(dsr_factory)
    result = await _erase(dsr_factory, ids["tenant_a"], ids["customer_a"])
    assert result["status"] == DsrStatus.COMPLETED

    async with dsr_factory() as session:
        customer = await session.get(Customer, ids["customer_a"])
        assert customer is not None
        assert customer.name == REDACTION_MARKER
        assert customer.email is None
        assert customer.phone is None
        assert customer.first_name is None
        assert customer.last_name is None
        assert customer.custom_metadata == {}
        assert customer.tags == []

        message = (await session.execute(select(Message))).scalars().one()
        assert message.content == REDACTION_MARKER
        assert message.arabic_text is None
        assert message.english_text is None
        assert message.custom_metadata == {}

        conversation = (await session.execute(select(Conversation))).scalars().one()
        assert conversation.summary == REDACTION_MARKER
        assert conversation.context == {}

        approval = (await session.execute(select(Approval))).scalars().one()
        assert approval.action_description == REDACTION_MARKER
        assert approval.action_details == {}
        assert approval.tool_parameters == {}
        assert approval.approver_notes is None
        assert approval.scrubbed_at is not None

        interaction = (await session.execute(select(Interaction))).scalars().one()
        assert interaction.tool_parameters == {}
        assert interaction.result is None
        assert interaction.error_message is None

        case = (await session.execute(select(SupportCase))).scalars().one()
        assert case.subject == REDACTION_MARKER
        assert case.description == REDACTION_MARKER
        assert case.resolution is None

        events = (
            (
                await session.execute(
                    select(AuditEvent).where(AuditEvent.action == "conversation.created")
                )
            )
            .scalars()
            .all()
        )
        assert events[0].description == REDACTION_MARKER
        assert events[0].details == {}


@pytest.mark.asyncio
async def test_tenant_a_cannot_export_or_erase_tenant_b(dsr_factory):
    ids = await _seed(dsr_factory)

    exported = await _export(dsr_factory, ids["tenant_a"], ids["customer_b"])
    assert exported["status"] == DsrStatus.NOT_FOUND
    assert "body" not in exported

    erased = await _erase(dsr_factory, ids["tenant_a"], ids["customer_b"])
    assert erased["status"] == DsrStatus.NOT_FOUND

    async with dsr_factory() as session:
        other = await session.get(Customer, ids["customer_b"])
        assert other is not None
        assert other.email == "subject-b@example.com"
        assert other.name == "Customer B"


@pytest.mark.asyncio
async def test_legal_hold_blocks_erasure(dsr_factory, monkeypatch):
    ids = await _seed(dsr_factory)
    monkeypatch.setattr(settings, "LEGAL_HOLD", True)

    result = await _erase(dsr_factory, ids["tenant_a"], ids["customer_a"])
    assert result["status"] == DsrStatus.BLOCKED_LEGAL_HOLD

    async with dsr_factory() as session:
        customer = await session.get(Customer, ids["customer_a"])
        assert customer is not None
        assert customer.email == "subject-a@example.com"


@pytest.mark.asyncio
async def test_second_erasure_is_noop(dsr_factory):
    ids = await _seed(dsr_factory)
    first = await _erase(dsr_factory, ids["tenant_a"], ids["customer_a"])
    assert first["status"] == DsrStatus.COMPLETED

    second = await _erase(dsr_factory, ids["tenant_a"], ids["customer_a"])
    assert second["status"] == DsrStatus.NOOP


@pytest.mark.asyncio
async def test_erasure_dry_run_writes_nothing(dsr_factory):
    ids = await _seed(dsr_factory)
    result = await _erase(dsr_factory, ids["tenant_a"], ids["customer_a"], apply=False)
    assert result["status"] == DsrStatus.DRY_RUN
    assert result["counts"]["messages"] == 1

    async with dsr_factory() as session:
        customer = await session.get(Customer, ids["customer_a"])
        assert customer is not None
        assert customer.email == "subject-a@example.com"
        assert (await session.execute(select(DsrRequest))).scalars().all() == []


@pytest.mark.asyncio
async def test_consent_grant_then_withdraw(dsr_factory):
    ids = await _seed(dsr_factory)

    async with dsr_factory() as session:
        granted = await record_consent(
            session,
            tenant_id=ids["tenant_a"],
            customer_id=ids["customer_a"],
            purpose="call-recording",
            status=ConsentStatus.GRANTED,
            source="pilot-consent-form-v1",
            apply=True,
        )
    assert granted["status"] == DsrStatus.COMPLETED

    async with dsr_factory() as session:
        row = (
            (
                await session.execute(
                    select(ConsentRecord).where(ConsentRecord.purpose == "call-recording")
                )
            )
            .scalars()
            .one()
        )
        assert row.status == ConsentStatus.GRANTED
        assert row.granted_at is not None
        assert row.withdrawn_at is None

    async with dsr_factory() as session:
        withdrawn = await record_consent(
            session,
            tenant_id=ids["tenant_a"],
            customer_id=ids["customer_a"],
            purpose="call-recording",
            status=ConsentStatus.WITHDRAWN,
            apply=True,
        )
    assert withdrawn["status"] == DsrStatus.COMPLETED

    async with dsr_factory() as session:
        row = (
            (
                await session.execute(
                    select(ConsentRecord).where(ConsentRecord.purpose == "call-recording")
                )
            )
            .scalars()
            .one()
        )
        assert row.status == ConsentStatus.WITHDRAWN
        assert row.withdrawn_at is not None

    async with dsr_factory() as session:
        again = await record_consent(
            session,
            tenant_id=ids["tenant_a"],
            customer_id=ids["customer_a"],
            purpose="call-recording",
            status=ConsentStatus.WITHDRAWN,
            apply=True,
        )
    assert again["status"] == DsrStatus.NOOP
