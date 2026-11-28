"""The signed queue pass (3.8; 3.24 D20)."""

import base64
import hashlib
import hmac
import secrets
import time
from uuid import UUID

from src.queue import models as queue_models

# Key id, pass id, account, Show, let-in time, end time and signature.
PASS_PARTS = 7


class QueuePasses:
    """The signed queue pass:
    `<key id>.<pass id>.<account id>.<show id>.<let-in ms>.<end ms>.<signature>`.

    HMAC-SHA256 over the first six parts, base64url without padding. Checking the signature reads
    no store, so a pass still means something after the store restarts (3.11). Built once from the
    settings, like a client.
    """

    def __init__(self, settings: queue_models.QueueSettings) -> None:
        self.signing_key_id = settings.pass_signing_key_id
        self.keys = {
            key_id: key.get_secret_value().encode() for key_id, key in settings.pass_keys.items()
        }
        self.life_seconds = settings.pass_life_seconds

    def _signature(self, key_id: str, body: str) -> str:
        digest = hmac.new(self.keys[key_id], body.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()

    def value_for(
        self, pass_id: UUID, account_id: UUID, show_id: UUID, let_in_ms: int, ends_ms: int
    ) -> str:
        key_id = self.signing_key_id
        body = f"{key_id}.{pass_id}.{account_id}.{show_id}.{let_in_ms}.{ends_ms}"
        return f"{body}.{self._signature(key_id, body)}"

    def issue(self, *, account_id: UUID, show_id: UUID, ends_ms: int | None = None) -> str:
        """A pass that starts now, ending after its life or at `ends_ms`. Its id comes from
        `secrets` (low-level 10 H5, C10)."""
        pass_id = UUID(bytes=secrets.token_bytes(16), version=4)
        let_in_ms = int(time.time() * 1000)
        if ends_ms is None:
            ends_ms = let_in_ms + self.life_seconds * 1000
        return self.value_for(pass_id, account_id, show_id, let_in_ms, ends_ms)

    def valid(self, value: str | None, *, account_id: UUID, show_id: UUID) -> bool:
        """Whether this is our pass for this account and Show that has not reached its end."""
        times = self.signed_times(value, account_id=account_id, show_id=show_id)
        return times is not None and time.time() * 1000 < times[1]

    def signed_times(
        self, value: str | None, *, account_id: UUID, show_id: UUID
    ) -> tuple[int, int] | None:
        """The let-in time and end written in this account's own pass for this Show, or None when
        the value is not such a pass. While the store holds the inside
        set, that set says whether the pass still holds; a Reservation can outlast the signed
        end.

        The signature is checked first, with `hmac.compare_digest` on bytes (it raises on a `str`
        that is not ASCII), so every part read after it is one we wrote.
        """
        parts = (value or "").split(".")
        if len(parts) != PASS_PARTS or parts[0] not in self.keys:
            return None
        body, signature = ".".join(parts[:-1]), parts[-1]
        expected = self._signature(parts[0], body)
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            return None
        _, _, account, show, let_in_ms, ends_ms, _ = parts
        if account != str(account_id) or show != str(show_id):
            return None
        return int(let_in_ms), int(ends_ms)
