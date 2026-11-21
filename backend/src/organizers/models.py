"""The organizers area's models and error codes (low-level 4: few, big files)."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import Field

from src.core.models import RequestModel, ResponseModel


class ProfileStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ErrorCode(StrEnum):
    ORGANIZER_PROFILE_NOT_FOUND = "ORGANIZER_PROFILE_NOT_FOUND"


class ProfileRequest(RequestModel):
    """What an Organizer sends: only these four fields (C3: the status and the role are never
    the body's). The limits are plain ones picked at build time (03-02, Decisions)."""

    organization_name: str = Field(min_length=1, max_length=200)
    # Digits with an optional leading plus, spaces, brackets and hyphens: how a phone is written.
    phone: str = Field(min_length=7, max_length=20, pattern=r"^\+?[0-9][0-9 ()-]*$")
    website: str | None = Field(default=None, max_length=200, pattern=r"^https?://\S+$")
    about: str = Field(min_length=1, max_length=2000)


class OrganizerProfile(ResponseModel):
    """One `organizer_profile` row as the API answers it; never the account's ID (3.23)."""

    id: UUID
    organization_name: str
    phone: str
    website: str | None
    about: str
    status: ProfileStatus
    applied_at: datetime
    created_at: datetime
    updated_at: datetime
