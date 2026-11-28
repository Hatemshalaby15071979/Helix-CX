"""Temporal validity for documents and policies.

A document is usable for a **current-policy** question only while ``now`` falls
inside ``[effective_from, effective_to)`` and the document has not been
superseded. A **historical** question asks what was in force at a given instant,
so it may use a version that is expired or superseded today as long as that
instant was inside its interval.

The classification is kept in one pure function so retrieval (SQL), the
answerability gate and the API all agree on what "current" means. All
comparisons are timezone-aware; a naive timestamp is read as UTC rather than as
the host's local time, which would silently shift a policy boundary.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from app.models.document import DocumentStatus


class TemporalState(StrEnum):
    """Where a document sits relative to an instant."""

    DRAFT = "draft"
    SCHEDULED = "scheduled"
    CURRENT = "current"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"
    ARCHIVED = "archived"
    UNKNOWN = "unknown"


class TemporalMode(StrEnum):
    """Which question is being asked."""

    CURRENT = "current"
    HISTORICAL = "historical"


def as_utc(value: datetime | None) -> datetime | None:
    """Return ``value`` in UTC, treating a naive timestamp as UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class TemporalValidity:
    """The interval in which a document is the current version of its policy."""

    start: datetime | None
    end: datetime | None

    def contains(self, instant: datetime) -> bool:
        instant = as_utc(instant) or instant
        if self.start is None or self.start > instant:
            return False
        return self.end is None or self.end > instant


def validity_of(document) -> TemporalValidity:
    """Read the validity interval from a ``Document`` (or any object with the fields)."""
    return TemporalValidity(
        start=as_utc(getattr(document, "effective_from", None)),
        end=as_utc(getattr(document, "effective_to", None)),
    )


def state_of(
    *,
    status: str,
    effective_from: datetime | None,
    effective_to: datetime | None,
    superseded_by_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> TemporalState:
    """Classify one document at ``now``.

    Supersession is checked before the dates because a superseded document also
    has ``effective_to`` set; reporting it as merely expired would hide the
    reason it must not be cited for a current-policy answer.
    """
    now = as_utc(now) or datetime.now(UTC)

    if status == DocumentStatus.DRAFT.value:
        return TemporalState.DRAFT
    if status == DocumentStatus.DELETED.value:
        return TemporalState.ARCHIVED
    if superseded_by_id is not None:
        return TemporalState.SUPERSEDED

    start = as_utc(effective_from)
    end = as_utc(effective_to)
    if start is None:
        return TemporalState.UNKNOWN
    if start > now:
        return TemporalState.SCHEDULED
    if end is not None and end <= now:
        return TemporalState.EXPIRED
    if status == DocumentStatus.ARCHIVED.value:
        return TemporalState.ARCHIVED
    return TemporalState.CURRENT


def is_citable_now(
    *,
    status: str,
    effective_from: datetime | None,
    effective_to: datetime | None,
    superseded_by_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> bool:
    """Whether the document may be cited in a current-policy answer."""
    return (
        state_of(
            status=status,
            effective_from=effective_from,
            effective_to=effective_to,
            superseded_by_id=superseded_by_id,
            now=now,
        )
        is TemporalState.CURRENT
    )
