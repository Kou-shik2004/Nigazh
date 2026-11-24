"""The organizers area's models and error codes (low-level 4: few, big files)."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import Field

from src.core.models import RequestModel, ResponseModel
from src.core.pages import PageQuery


class ProfileStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ErrorCode(StrEnum):
    ORGANIZER_PROFILE_NOT_FOUND = "ORGANIZER_PROFILE_NOT_FOUND"
    ORGANIZER_PROFILE_ALREADY_DECIDED = "ORGANIZER_PROFILE_ALREADY_DECIDED"
    # A Buyer who has started a payment cannot become an Organizer: one role for each account
    # (3.22).
    ACCOUNT_HAS_PAYMENTS = "ACCOUNT_HAS_PAYMENTS"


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


class AdminProfile(OrganizerProfile):
    """What the Admin sees: the profile and who sent it. The name and email are the account's copy
    (3.22) and are null once the deletion job has erased them."""

    account_name: str | None
    account_email: str | None


class ProfileSort(StrEnum):
    """The only order of the Admin's list (3.17): oldest first, the waiting list in order."""

    APPLIED_AT = "appliedAt"


class AdminProfilesQuery(PageQuery):
    # 3.17: 50 by default, at most 100.
    page_size: int = Field(default=50, ge=1, le=100)
    sort_by: ProfileSort = ProfileSort.APPLIED_AT
    # The waiting list unless asked for another status.
    status: ProfileStatus = ProfileStatus.PENDING
