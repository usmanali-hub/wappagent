"""Parser for WhatsApp Business Platform webhook payloads.

The payload shape follows Meta's documented webhook format
(object/entry/changes/value with ``messages`` and ``statuses`` arrays).
Transport is simulated: this module parses dicts, it never talks to Meta.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class InboundMessage:
    message_id: str
    from_wa_id: str
    timestamp: datetime
    msg_type: str
    text: str = ""
    contact_name: str = ""
    reply_id: str = ""          # interactive button/list reply id
    raw: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class StatusUpdate:
    message_id: str
    recipient_wa_id: str
    status: str                 # sent | delivered | read | failed
    timestamp: datetime
    errors: tuple[dict[str, Any], ...] = ()


@dataclass
class ParsedWebhook:
    messages: list[InboundMessage] = field(default_factory=list)
    statuses: list[StatusUpdate] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _ts(value: Any) -> datetime:
    """WhatsApp timestamps are epoch seconds as strings."""
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return datetime.now(timezone.utc)


def _extract_text(msg: dict[str, Any]) -> tuple[str, str]:
    """Return (text, reply_id) for the message types we understand."""
    mtype = msg.get("type", "")
    if mtype == "text":
        return (msg.get("text") or {}).get("body", ""), ""
    if mtype == "button":  # quick-reply button tap on a template
        btn = msg.get("button") or {}
        return btn.get("text", ""), btn.get("payload", "")
    if mtype == "interactive":
        inter = msg.get("interactive") or {}
        reply = inter.get("button_reply") or inter.get("list_reply") or {}
        return reply.get("title", ""), reply.get("id", "")
    if mtype in ("image", "video", "document"):
        return (msg.get(mtype) or {}).get("caption", ""), ""
    return "", ""


def parse_webhook(payload: Any) -> ParsedWebhook:
    """Parse one webhook delivery. Malformed pieces are collected in
    ``errors`` instead of raising, so one bad entry cannot drop the rest
    of a batched delivery (Meta batches multiple messages per POST)."""
    out = ParsedWebhook()
    if not isinstance(payload, dict):
        out.errors.append("payload is not a JSON object")
        return out
    if payload.get("object") not in (None, "whatsapp_business_account"):
        out.errors.append(f"unexpected object: {payload.get('object')!r}")
        return out
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            if change.get("field") != "messages":
                continue
            value = change.get("value") or {}
            names = {
                c.get("wa_id", ""): (c.get("profile") or {}).get("name", "")
                for c in value.get("contacts") or []
            }
            for msg in value.get("messages") or []:
                mid, sender = msg.get("id", ""), msg.get("from", "")
                if not mid or not sender:
                    out.errors.append("message missing id/from, skipped")
                    continue
                text, reply_id = _extract_text(msg)
                out.messages.append(InboundMessage(
                    message_id=mid,
                    from_wa_id=sender,
                    timestamp=_ts(msg.get("timestamp")),
                    msg_type=msg.get("type", "unknown"),
                    text=text.strip(),
                    contact_name=names.get(sender, ""),
                    reply_id=reply_id,
                    raw=msg,
                ))
            for st in value.get("statuses") or []:
                if not st.get("id"):
                    out.errors.append("status missing id, skipped")
                    continue
                out.statuses.append(StatusUpdate(
                    message_id=st["id"],
                    recipient_wa_id=st.get("recipient_id", ""),
                    status=st.get("status", "unknown"),
                    timestamp=_ts(st.get("timestamp")),
                    errors=tuple(st.get("errors") or ()),
                ))
    return out


def make_text_webhook(wa_id: str, body: str, message_id: str,
                      timestamp: datetime, name: str = "Customer") -> dict[str, Any]:
    """Build a simulated inbound text webhook (used by the CLI demo,
    the eval harness, and tests)."""
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "SIMULATED_WABA_ID",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": "15550000000",
                                 "phone_number_id": "SIMULATED_PHONE_ID"},
                    "contacts": [{"profile": {"name": name}, "wa_id": wa_id}],
                    "messages": [{
                        "from": wa_id, "id": message_id,
                        "timestamp": str(int(timestamp.timestamp())),
                        "type": "text", "text": {"body": body},
                    }],
                },
            }],
        }],
    }
