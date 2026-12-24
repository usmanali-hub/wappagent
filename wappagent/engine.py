"""Conversation engine: state machine, slot filling, 24-hour customer
service window, human handoff, idempotency, and session expiry.

Transport is simulated. The engine consumes parsed inbound messages and
returns WhatsApp API payload dicts; nothing is sent anywhere.
"""
from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from . import replies
from .intent import detect_intent
from .parser import InboundMessage, StatusUpdate, parse_webhook

WINDOW = timedelta(hours=24)          # Meta customer service window
SESSION_TTL = timedelta(minutes=30)   # idle flow state is dropped
HANDOFF_TTL = timedelta(hours=4)      # bot stays paused for a human


class CustomerServiceWindowClosed(Exception):
    """Free-form message attempted outside the 24-hour window.
    Meta requires a pre-approved template message instead."""


@dataclass(frozen=True)
class Slot:
    name: str
    prompt: str


FLOWS: dict[str, tuple[Slot, ...]] = {
    "order": (
        Slot("item", "What would you like to order?"),
        Slot("quantity", "How many do you need?"),
        Slot("name", "What name should we put on the order?"),
        Slot("address", "What is the delivery address?"),
    ),
    "appointment": (
        Slot("service", "Which service do you need?"),
        Slot("date", "Which date works for you? (e.g. tomorrow, or 2026-12-30)"),
        Slot("time", "What time? (e.g. 3pm or 15:00)"),
        Slot("name", "What name should we book it under?"),
    ),
    "support": (
        Slot("issue", "Sorry to hear that. What is the problem?"),
        Slot("urgency", "How urgent is it?"),
        Slot("name", "What is your name so the team can follow up?"),
    ),
}

FLOW_FOR_INTENT = {"order": "order", "appointment": "appointment",
                   "support": "support"}

INFO_REPLIES = {
    "greeting": "Hello! How can we help? You can order, book an appointment, or ask for support.",
    "pricing": "Prices depend on the item or service. Tell me what you need and I will quote it, or type 'order' to start an order.",
    "hours": "We are open Monday to Saturday, 9am to 9pm.",
    "location": "We are at 12 Market Street. Reply 'appointment' to book a visit.",
    "thanks": "You are welcome!",
    "goodbye": "Goodbye, take care!",
}

_YES = {"yes", "y", "confirm", "confirmed", "ok", "okay", "sure", "correct"}
_NO = {"no", "n", "cancel", "wrong", "stop"}
_DATE_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|today|tomorrow|monday|tuesday|wednesday|"
    r"thursday|friday|saturday|sunday|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|"
    r"jul|aug|sep|oct|nov|dec)[a-z]*)\b", re.I)
_TIME_RE = re.compile(r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2})\b", re.I)
_NAME_RE = re.compile(r"\b(?:my name is|i am|this is)\s+([A-Za-z][A-Za-z ]{1,30})", re.I)
_ADDR_RE = re.compile(r"\b(?:address is|deliver to|delivery address[:]?)\s+(.+)", re.I)
_QTY_ITEM_RE = re.compile(
    r"\b(?:order|buy|get me|i want|i need)\s+(\d{1,4})\s+([a-z][a-z ]{1,40})", re.I)
_SERVICE_RE = re.compile(
    r"\b(?:appointment|booking|book(?:ing)?(?: an appointment)?)\s+for\s+(?:a\s+|an\s+)?([a-z][a-z ]{1,30})", re.I)
_URGENCY = {"urgent": "urgent", "asap": "urgent", "emergency": "urgent",
            "high": "urgent", "normal": "normal", "medium": "normal",
            "low": "low", "not urgent": "low"}
_TRAILING = {"please", "thanks", "thank", "you", "today", "tomorrow", "at",
             "on", "monday", "tuesday", "wednesday", "thursday", "friday",
             "saturday", "sunday", "for", "me"}


def _clean_phrase(phrase: str) -> str:
    words = phrase.strip(" .").split()
    while words and words[-1] in _TRAILING:
        words.pop()
    return " ".join(words)


@dataclass
class Session:
    wa_id: str
    state: str = "idle"               # idle | in_flow | confirm | handed_off
    flow: str = ""
    slots: dict[str, str] = field(default_factory=dict)
    last_inbound_at: Optional[datetime] = None
    last_activity_at: Optional[datetime] = None
    handed_off_at: Optional[datetime] = None
    handoff_reason: str = ""
    unknown_streak: int = 0
    completed: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class HandleResult:
    replies: list[dict[str, Any]] = field(default_factory=list)
    intent: str = "unknown"
    duplicate: bool = False
    state: str = "idle"
    flow: str = ""
    completed: bool = False
    handed_off: bool = False
    session_expired: bool = False
    window_open: bool = True
    notes: list[str] = field(default_factory=list)


class ConversationEngine:
    def __init__(self, dedupe_capacity: int = 10_000,
                 session_ttl: timedelta = SESSION_TTL):
        self.sessions: dict[str, Session] = {}
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._dedupe_capacity = dedupe_capacity
        self.session_ttl = session_ttl
        self.statuses: dict[str, str] = {}
        self.stats = {"processed": 0, "duplicates": 0, "handoffs": 0,
                      "completed_flows": 0, "expired_sessions": 0}

    # -- window ---------------------------------------------------------
    def window_open(self, wa_id: str, now: datetime) -> bool:
        s = self.sessions.get(wa_id)
        return bool(s and s.last_inbound_at
                    and now - s.last_inbound_at <= WINDOW)

    def proactive_message(self, wa_id: str, body: str, now: datetime,
                          template_name: Optional[str] = None,
                          template_params: tuple[str, ...] = ()) -> dict[str, Any]:
        """Business-initiated message. Inside the 24h window free-form
        text is allowed; outside it only a template may be sent."""
        if self.window_open(wa_id, now):
            return replies.text_reply(wa_id, body)
        if template_name:
            return replies.template_reply(wa_id, template_name,
                                          parameters=template_params)
        raise CustomerServiceWindowClosed(
            f"24h window closed for {wa_id}; a template message is required")

    # -- statuses -------------------------------------------------------
    def handle_status(self, status: StatusUpdate) -> bool:
        """Record a delivery status. Returns False for a duplicate
        delivery of the same status (webhooks are at-least-once)."""
        if self.statuses.get(status.message_id) == status.status:
            return False
        self.statuses[status.message_id] = status.status
        return True

    def handle_webhook(self, payload: Any,
                       now: Optional[datetime] = None) -> list[HandleResult]:
        parsed = parse_webhook(payload)
        results = [self.handle_message(m, now=now) for m in parsed.messages]
        for st in parsed.statuses:
            self.handle_status(st)
        return results

    # -- main entry -----------------------------------------------------
    def handle_message(self, msg: InboundMessage,
                       now: Optional[datetime] = None) -> HandleResult:
        now = now or msg.timestamp
        if msg.message_id in self._seen:
            self.stats["duplicates"] += 1
            s = self.sessions.get(msg.from_wa_id)
            return HandleResult(duplicate=True,
                                state=s.state if s else "idle",
                                flow=s.flow if s else "",
                                notes=["duplicate webhook delivery ignored"])
        self._seen[msg.message_id] = None
        while len(self._seen) > self._dedupe_capacity:
            self._seen.popitem(last=False)
        self.stats["processed"] += 1

        s = self.sessions.setdefault(msg.from_wa_id, Session(msg.from_wa_id))
        result = HandleResult()
        # Session expiry: stale flow/handoff state is dropped first.
        if s.last_activity_at and s.state in ("in_flow", "confirm") \
                and now - s.last_activity_at > self.session_ttl:
            self._reset_flow(s)
            result.session_expired = True
            self.stats["expired_sessions"] += 1
        if s.state == "handed_off" and s.handed_off_at \
                and now - s.handed_off_at > HANDOFF_TTL:
            s.state, s.handoff_reason = "idle", ""
            result.notes.append("handoff expired, bot resumed")

        s.last_inbound_at = max(filter(None, [s.last_inbound_at, msg.timestamp]),
                                default=msg.timestamp)
        s.last_activity_at = now
        result.window_open = now - msg.timestamp <= WINDOW

        text = (msg.text or "").strip()
        intent = detect_intent(text).intent if text else "unknown"
        result.intent = intent

        # A very delayed webhook: the window may already be closed, so a
        # free-form reply would be rejected by Meta. Send a template.
        if not result.window_open:
            result.replies = [replies.template_reply(
                s.wa_id, "reengagement", parameters=(s.wa_id,))]
            result.notes.append("inbound older than 24h; template reply sent")
            result.state, result.flow = s.state, s.flow
            return result

        if s.state == "handed_off":
            if text.lower() in ("resume", "bot", "restart"):
                s.state, s.handoff_reason = "idle", ""
                result.replies = [self._menu(s.wa_id,
                                             "Back with the assistant. How can we help?")]
            else:
                result.notes.append("bot paused: human handling this chat")
            result.state, result.flow = s.state, s.flow
            result.handed_off = s.state == "handed_off"
            return result

        prefix = "Your previous session expired, so we are starting fresh.\n" \
            if result.session_expired else ""
        self._dispatch(s, msg, text, intent, result, now)
        if prefix and result.replies and result.replies[0]["type"] == "text":
            result.replies[0]["text"]["body"] = \
                prefix + result.replies[0]["text"]["body"]
        result.state, result.flow = s.state, s.flow
        result.handed_off = s.state == "handed_off"
        return result

    # -- dispatch -------------------------------------------------------
    def _dispatch(self, s: Session, msg: InboundMessage, text: str,
                  intent: str, result: HandleResult, now: datetime) -> None:
        low = text.lower().strip(" .!")

        if msg.reply_id.startswith("flow_"):
            self._start_flow(s, msg.reply_id[5:], text, result)
            return
        if intent == "human" or low in ("agent", "human"):
            self._handoff(s, "customer asked for a human", result, now)
            return
        if s.state in ("in_flow", "confirm") and (intent == "cancel" or low in _NO and s.state == "in_flow"):
            flow = s.flow
            self._reset_flow(s)
            result.replies = [self._menu(s.wa_id, f"Cancelled your {flow}. Anything else?")]
            result.notes.append(f"{flow} flow cancelled by customer")
            return

        if s.state == "confirm":
            if low in _YES or msg.reply_id == "confirm_yes":
                record = {"flow": s.flow, "slots": dict(s.slots),
                          "completed_at": now.isoformat()}
                s.completed.append(record)
                self.stats["completed_flows"] += 1
                flow = s.flow
                self._reset_flow(s)
                result.completed = True
                label = {"support": "support ticket"}.get(flow, flow)
                seq = sum(1 for c in s.completed if c["flow"] == flow)
                result.replies = [replies.text_reply(
                    s.wa_id, f"Done! Your {label} is confirmed. "
                             f"Reference: {flow.upper()}-{seq:04d}")]
            elif low in _NO or msg.reply_id == "confirm_no":
                flow = s.flow
                self._reset_flow(s)
                result.replies = [self._menu(s.wa_id, f"No problem, cancelled the {flow}.")]
            else:
                result.replies = [self._confirm_reply(s)]
                result.notes.append("awaiting yes/no confirmation")
            return

        if s.state == "in_flow":
            self._fill_slots(s, text, msg)
            result.replies = [self._next_prompt(s)]
            return

        # idle
        if intent in FLOW_FOR_INTENT:
            self._start_flow(s, FLOW_FOR_INTENT[intent], text, result)
        elif intent == "cancel":
            result.replies = [self._menu(s.wa_id,
                                         "There is nothing in progress to cancel.")]
        elif intent in INFO_REPLIES:
            s.unknown_streak = 0
            result.replies = [replies.text_reply(s.wa_id, INFO_REPLIES[intent])]
        else:
            s.unknown_streak += 1
            if s.unknown_streak >= 3:
                self._handoff(s, "3 unrecognized messages in a row", result, now)
            else:
                result.replies = [self._menu(
                    s.wa_id, "Sorry, I did not understand that. "
                             "Please choose an option:")]

    # -- flows ----------------------------------------------------------
    def _start_flow(self, s: Session, flow: str, text: str,
                    result: HandleResult) -> None:
        if flow not in FLOWS:
            result.replies = [self._menu(s.wa_id, "Please choose an option:")]
            return
        s.state, s.flow, s.slots, s.unknown_streak = "in_flow", flow, {}, 0
        self._fill_slots(s, text, None, initial=True)
        result.replies = [self._next_prompt(s)]

    def _reset_flow(self, s: Session) -> None:
        s.state, s.flow, s.slots = "idle", "", {}

    def _handoff(self, s: Session, reason: str, result: HandleResult,
                 now: datetime) -> None:
        s.state, s.handoff_reason, s.handed_off_at = "handed_off", reason, now
        s.flow, s.slots = "", {}
        self.stats["handoffs"] += 1
        result.replies = [replies.text_reply(
            s.wa_id, "Connecting you to a team member. "
                     "They will reply here shortly.")]

    def _menu(self, wa_id: str, body: str) -> dict[str, Any]:
        return replies.button_reply(wa_id, body, [
            ("flow_order", "Place order"),
            ("flow_appointment", "Book appointment"),
            ("flow_support", "Get support"),
        ])

    def _confirm_reply(self, s: Session) -> dict[str, Any]:
        lines = [f"Please confirm your {s.flow}:"]
        lines += [f"- {k}: {v}" for k, v in s.slots.items()]
        return replies.button_reply(s.wa_id, "\n".join(lines), [
            ("confirm_yes", "Confirm"), ("confirm_no", "Cancel")])

    def _next_prompt(self, s: Session) -> dict[str, Any]:
        for slot in FLOWS[s.flow]:
            if slot.name not in s.slots:
                if slot.name == "urgency":
                    return replies.button_reply(s.wa_id, slot.prompt, [
                        ("urgency_urgent", "Urgent"),
                        ("urgency_normal", "Normal"),
                        ("urgency_low", "Low")])
                return replies.text_reply(s.wa_id, slot.prompt)
        s.state = "confirm"
        return self._confirm_reply(s)

    def _fill_slots(self, s: Session, text: str,
                    msg: Optional[InboundMessage], initial: bool = False) -> None:
        """Opportunistic extraction, then fill the awaited slot with the
        raw answer if it validates."""
        if msg and msg.reply_id.startswith("urgency_"):
            s.slots["urgency"] = msg.reply_id[8:]
            return
        awaiting_before = "" if initial else self._awaiting(s)
        low = text.lower()
        wanted = {slot.name for slot in FLOWS[s.flow]}
        if "quantity" in wanted and "quantity" not in s.slots:
            m = _QTY_ITEM_RE.search(low)
            if m:
                s.slots["quantity"] = m.group(1)
                if "item" in wanted:
                    s.slots.setdefault("item", _clean_phrase(m.group(2)))
            elif not initial:
                m = re.search(r"\b(\d{1,4})\b", low)
                if m and self._awaiting(s) == "quantity":
                    s.slots["quantity"] = m.group(1)
        if "service" in wanted and "service" not in s.slots:
            m = _SERVICE_RE.search(low)
            if m:
                s.slots["service"] = _clean_phrase(m.group(1))
        if "date" in wanted and "date" not in s.slots:
            m = _DATE_RE.search(low)
            if m:
                s.slots["date"] = m.group(1)
        if "time" in wanted and "time" not in s.slots:
            m = _TIME_RE.search(low)
            if m:
                s.slots["time"] = m.group(1).replace(" ", "")
        if "name" in wanted and "name" not in s.slots:
            m = _NAME_RE.search(text)
            if m:
                s.slots["name"] = m.group(1).strip(" .").title()
        if "address" in wanted and "address" not in s.slots:
            m = _ADDR_RE.search(text)
            if m:
                s.slots["address"] = m.group(1).strip(" .")
        if "urgency" in wanted and "urgency" not in s.slots:
            for phrase, value in _URGENCY.items():
                if phrase in low:
                    s.slots["urgency"] = value
                    break
        if initial:
            # A support opener usually already describes the issue.
            generic = {"support", "support please", "help", "help me",
                       "i need support", "i have a problem"}
            if s.flow == "support" and low.strip(" .!") not in generic \
                    and len(text) >= 8:
                s.slots.setdefault("issue", text)
            return
        # Fill only the slot that was awaited before extraction, so an
        # extracted answer (e.g. a name) cannot leak into the next slot.
        if awaiting_before == "item" and "item" not in s.slots:
            m = re.match(r"(\d{1,4})\s+(.+)", text)
            if m:
                s.slots.setdefault("quantity", m.group(1))
                s.slots["item"] = _clean_phrase(m.group(2).lower())
                return
        if awaiting_before and awaiting_before not in s.slots and text:
            value = self._validate(awaiting_before, text)
            if value is not None:
                s.slots[awaiting_before] = value

    @staticmethod
    def _awaiting(s: Session) -> str:
        for slot in FLOWS[s.flow]:
            if slot.name not in s.slots:
                return slot.name
        return ""

    @staticmethod
    def _validate(slot: str, text: str) -> Optional[str]:
        value = text.strip(" .")
        if slot == "quantity":
            m = re.search(r"\d{1,4}", value)
            if m and 1 <= int(m.group()) <= 1000:
                return m.group()
            return None
        if slot == "date":
            m = _DATE_RE.search(value)
            return m.group(1) if m else None
        if slot == "time":
            m = _TIME_RE.search(value)
            return m.group(1).replace(" ", "") if m else None
        if slot == "urgency":
            return _URGENCY.get(value.lower())
        if slot == "name":
            return value.title() if re.fullmatch(r"[A-Za-z][A-Za-z ]{1,40}", value) else None
        if slot == "address":
            return value if len(value) >= 8 else None
        return value if len(value) >= 2 else None  # item / service / issue
