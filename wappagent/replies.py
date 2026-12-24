"""Builders for WhatsApp Cloud API send-message payload dicts.

These produce the exact JSON shapes the API expects; sending them is
out of scope (transport is simulated, no credentials, no network).
Validation mirrors documented API limits (button count/title length,
text body length) so invalid payloads fail locally, not at Meta.
"""
from __future__ import annotations

from typing import Any, Sequence


def _base(to: str, msg_type: str) -> dict[str, Any]:
    if not to or not to.isdigit():
        raise ValueError(f"recipient wa_id must be digits only, got {to!r}")
    return {"messaging_product": "whatsapp", "recipient_type": "individual",
            "to": to, "type": msg_type}


def text_reply(to: str, body: str) -> dict[str, Any]:
    if not body.strip():
        raise ValueError("text body must not be empty")
    if len(body) > 4096:
        raise ValueError("text body exceeds 4096 characters")
    payload = _base(to, "text")
    payload["text"] = {"body": body}
    return payload


def template_reply(to: str, template_name: str, language: str = "en_US",
                   parameters: Sequence[str] = ()) -> dict[str, Any]:
    """Template message: the only kind allowed outside the 24h window.
    The template itself must be pre-approved in WhatsApp Manager."""
    if not template_name:
        raise ValueError("template_name is required")
    payload = _base(to, "template")
    template: dict[str, Any] = {"name": template_name,
                                "language": {"code": language}}
    if parameters:
        template["components"] = [{
            "type": "body",
            "parameters": [{"type": "text", "text": str(p)} for p in parameters],
        }]
    payload["template"] = template
    return payload


def button_reply(to: str, body: str, buttons: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """Interactive reply buttons: API allows at most 3, titles <= 20 chars.
    ``buttons`` is a sequence of (id, title)."""
    if not 1 <= len(buttons) <= 3:
        raise ValueError("interactive buttons: 1 to 3 allowed")
    for btn_id, title in buttons:
        if not btn_id or len(btn_id) > 256:
            raise ValueError(f"bad button id {btn_id!r}")
        if not title or len(title) > 20:
            raise ValueError(f"button title must be 1-20 chars, got {title!r}")
    payload = _base(to, "interactive")
    payload["interactive"] = {
        "type": "button",
        "body": {"text": body},
        "action": {"buttons": [
            {"type": "reply", "reply": {"id": bid, "title": title}}
            for bid, title in buttons
        ]},
    }
    return payload


def list_reply(to: str, body: str, button_label: str,
               rows: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """Interactive list: at most 10 rows total. Rows are (id, title)."""
    if not 1 <= len(rows) <= 10:
        raise ValueError("interactive list: 1 to 10 rows allowed")
    if len(button_label) > 20:
        raise ValueError("list button label must be <= 20 chars")
    payload = _base(to, "interactive")
    payload["interactive"] = {
        "type": "list",
        "body": {"text": body},
        "action": {
            "button": button_label,
            "sections": [{"title": "Options", "rows": [
                {"id": rid, "title": title[:24]} for rid, title in rows
            ]}],
        },
    }
    return payload
