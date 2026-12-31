"""The shared inbox.

`Mailbox` is the whole of what the product needs from email. `StandInMailbox` implements it over the
synthetic .eml files in data/. A Microsoft 365 version would implement the same three methods with Microsoft
Graph (subscribe to the shared mailbox, fetch the MIME message, send as the shared mailbox).

The stand-in never sends anything. `send` only says so, and the approved text stays on the file.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..ingestion.email_parser import InboundEmail, parse_email

ADDRESS = "submissions@tarnfield.example"


@dataclass(frozen=True)
class Waiting:
    key: str
    kind: str               # new | reply
    email: InboundEmail
    raw: bytes


class Mailbox(Protocol):
    label: str
    is_stand_in: bool

    def waiting(self, delivered_ids: set[str]) -> list[Waiting]: ...
    def reply_to(self, message_id: str) -> Waiting | None: ...
    def send(self, to: str, subject: str, body: str) -> str: ...


class StandInMailbox:
    label = "Shared inbox (stand-in for Microsoft 365)"
    is_stand_in = True

    def __init__(self, folder: Path):
        self._new = [self._load(p, "new") for p in sorted((folder / "inbox").glob("*.eml"))]
        self._replies = [self._load(p, "reply") for p in sorted((folder / "replies").glob("*.eml"))]

    @staticmethod
    def _load(path: Path, kind: str) -> Waiting:
        raw = path.read_bytes()
        return Waiting(path.stem, kind, parse_email(raw), raw)

    def waiting(self, delivered_ids: set[str]) -> list[Waiting]:
        return sorted((w for w in self._new if w.email.message_id not in delivered_ids), key=lambda w: w.email.sent_at)

    def reply_to(self, message_id: str) -> Waiting | None:
        return next((w for w in self._replies if w.email.in_reply_to == message_id), None)

    def send(self, to: str, subject: str, body: str) -> str:
        return "simulated"          # nothing leaves the building
