"""The admin area's models (low-level 4: few, big files). It grows with the Admin's actions: 03-03
has the two Organizer decisions."""

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import Field

from src.core.models import ResponseModel
from src.core.pages import CursorQuery


class Action(StrEnum):
    """The kinds of `admin_action` row, which are also the names of the business events logged
    after the commit (low-level 7). Each layer adds its own."""

    ORGANIZER_APPROVED = "organizer_approved"
    ORGANIZER_REJECTED = "organizer_rejected"
    QUEUE_TURNED_ON = "queue_turned_on"
    SHOW_CANCELLED = "show_cancelled"
    REFUND_RETRIED = "refund_retried"
    ACCOUNT_SUSPENDED = "account_suspended"
    SUSPENSION_LIFTED = "suspension_lifted"
    # A deleted Organizer's Show: its text, date and time, or its Poster (13-09).
    SHOW_UPDATED = "show_updated"
    POSTER_REPLACED = "poster_replaced"


class TargetType(StrEnum):
    """What an action acted on: the table, in the singular."""

    ACCOUNT = "account"
    ORGANIZER_PROFILE = "organizer_profile"
    SHOW = "show"
    PAYMENT = "payment"


class AdminAction(ResponseModel):
    """One `admin_action` row as `GET /admin/actions` answers it. `kind` is the row's `action`."""

    id: UUID
    admin_id: UUID
    kind: Action
    target_type: TargetType
    target_id: UUID
    changes: dict[str, Any]
    created_at: datetime


class ActionsQuery(CursorQuery):
    # 3.17: 50 by default, at most 200.
    limit: int = Field(default=50, ge=1, le=200)
    kind: Action | None = None
    admin_id: UUID | None = None
    target_type: TargetType | None = None
    # One Show's or account's history is a type and an ID (3.17), together or not at all: its
    # index is `(target_type, target_id, created_at, id)`, so a type alone could not be read in
    # order from it. The service refuses one without the other, naming the missing field.
    target_id: UUID | None = None
