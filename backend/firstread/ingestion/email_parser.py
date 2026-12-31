"""Read a broker email (.eml) into a message and its attachments."""
from __future__ import annotations

import email
from dataclasses import dataclass
from datetime import datetime, timezone
from email import policy
from email.utils import parseaddr, parsedate_to_datetime

MAX_ATTACHMENTS = 15
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024


class EmailProblem(ValueError):
    pass


@dataclass(frozen=True)
class Attachment:
    filename: str
    media_type: str
    data: bytes


@dataclass(frozen=True)
class InboundEmail:
    message_id: str
    in_reply_to: str | None
    from_name: str
    from_address: str
    firm: str
    subject: str
    body: str
    sent_at: datetime
    attachments: tuple[Attachment, ...]


def safe_filename(name: str | None, fallback: str) -> str:
    """Keep the broker's file name for display, without path parts or control characters."""
    name = (name or fallback).replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ch.isprintable())[:120].strip()
    return name or fallback


def parse_email(raw: bytes) -> InboundEmail:
    msg = email.message_from_bytes(raw, policy=policy.default)
    name, address = parseaddr(str(msg.get("From", "")))
    message_id = str(msg.get("Message-ID", "")).strip()
    if not address or not message_id:
        raise EmailProblem("The email has no sender or message ID.")
    try:
        sent_at = parsedate_to_datetime(str(msg["Date"])).astimezone(timezone.utc)
    except (TypeError, ValueError):
        raise EmailProblem("The email has no readable date.") from None
    body_part = msg.get_body(preferencelist=("plain",))
    body = body_part.get_content().replace("\r\n", "\n").strip() if body_part else ""
    attachments = []
    for i, part in enumerate(msg.iter_attachments(), start=1):
        if len(attachments) >= MAX_ATTACHMENTS:
            raise EmailProblem(f"More than {MAX_ATTACHMENTS} attachments.")
        data = part.get_content()
        data = data.encode() if isinstance(data, str) else data
        if not isinstance(data, bytes):
            continue
        attachments.append(Attachment(safe_filename(part.get_filename(), f"attachment-{i}"), part.get_content_type(), data))
    firm = str(msg.get("Organization", "")).strip() or address.split("@")[-1]
    return InboundEmail(message_id, (str(msg["In-Reply-To"]).strip() if msg["In-Reply-To"] else None),
                        name or address, address, firm, str(msg.get("Subject", "(no subject)")).strip(),
                        body, sent_at, tuple(attachments))
