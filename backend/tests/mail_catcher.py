"""Mailpit's API for the tests (3.26, low-level 8): read the emails that arrived, set its faults.

Two catchers run: `CATCHER`, where every test's email lands, and `FAULTS`, the only one whose chaos
a test may change (its tests run in one xdist group, `FAULTS_GROUP`). Tests run in parallel and
share a catcher, so each test sends to its own address (`new_address`) and reads only that one.
"""

import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from tests.support import SERVICES

FAULTS_GROUP = "mailpit_faults"


def new_address() -> str:
    return f"buyer-{uuid.uuid4().hex[:12]}@inbox.example"


@dataclass(frozen=True)
class Catcher:
    host: str
    smtp_port: int
    api_port: int

    @property
    def api(self) -> str:
        return f"http://{self.host}:{self.api_port}/api/v1"

    def messages_to(self, address: str) -> list[dict[str, Any]]:
        answer = httpx.get(f"{self.api}/search", params={"query": f'to:"{address}"'}, timeout=5)
        answer.raise_for_status()
        messages: list[dict[str, Any]] = answer.json()["messages"]
        return messages

    def wait_for(self, address: str, count: int = 1, seconds: float = 10) -> list[dict[str, Any]]:
        """The full messages to `address` once `count` have arrived; fails naming what came."""
        found: list[dict[str, Any]] = []
        for _ in range(int(seconds / 0.1)):
            found = self.messages_to(address)
            if len(found) >= count:
                return [self.message(item["ID"]) for item in found]
            time.sleep(0.1)
        raise AssertionError(f"{count} email(s) to {address} expected, {len(found)} arrived")

    def message(self, message_id: str) -> dict[str, Any]:
        answer = httpx.get(f"{self.api}/message/{message_id}", timeout=5)
        answer.raise_for_status()
        message: dict[str, Any] = answer.json()
        return message

    def raw(self, message_id: str) -> bytes:
        answer = httpx.get(f"{self.api}/message/{message_id}/raw", timeout=5)
        answer.raise_for_status()
        return answer.content

    def part(self, message_id: str, part_id: str) -> bytes:
        answer = httpx.get(f"{self.api}/message/{message_id}/part/{part_id}", timeout=5)
        answer.raise_for_status()
        return answer.content

    def set_faults(self, **codes: int) -> None:
        """`sender=451` makes every MAIL FROM answer 451; a trigger left out answers normally.
        Triggers: `sender`, `recipient`, `authentication` (Mailpit's chaos, v1.20 and later)."""
        body = {
            trigger: {"ErrorCode": codes.get(trigger.lower(), 451), "Probability": 0}
            for trigger in ("Sender", "Recipient", "Authentication")
        }
        for name, code in codes.items():
            body[name.capitalize()] = {"ErrorCode": code, "Probability": 100}
        httpx.put(f"{self.api}/chaos", json=body, timeout=5).raise_for_status()


CATCHER = Catcher(SERVICES.mailpit_host, SERVICES.mailpit_smtp_port, SERVICES.mailpit_api_port)
FAULTS = Catcher(
    SERVICES.mailpit_faults_host,
    SERVICES.mailpit_faults_smtp_port,
    SERVICES.mailpit_faults_api_port,
)
