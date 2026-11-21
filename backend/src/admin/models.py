"""The admin area's models (low-level 4: few, big files). It grows with the Admin's actions: 03-03
has the two Organizer decisions."""

from enum import StrEnum


class Action(StrEnum):
    """The kinds of `admin_action` row, which are also the names of the business events logged
    after the commit (low-level 7). Each layer adds its own."""

    ORGANIZER_APPROVED = "organizer_approved"
    ORGANIZER_REJECTED = "organizer_rejected"


class TargetType(StrEnum):
    """What an action acted on: the table, in the singular."""

    ORGANIZER_PROFILE = "organizer_profile"
