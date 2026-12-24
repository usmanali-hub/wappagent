"""CLI demo simulator. Transport is simulated end to end: inbound
messages are fabricated webhook payloads, outbound replies are printed
payload dicts. No WhatsApp API, no credentials, no network.

Usage:
    python -m wappagent            # scripted demo conversation
    python -m wappagent --interactive
"""
from __future__ import annotations

import argparse
import itertools
import json
from datetime import datetime, timedelta, timezone

from .engine import ConversationEngine
from .parser import make_text_webhook

DEMO_SCRIPT = [
    "Hello",
    "I want to order 2 pizzas",
    "My name is Ayesha Khan",
    "Address is 44 Lake Road, Block C",
    "yes",
    "I need to book an appointment for a haircut",
    "tomorrow",
    "3pm",
    "Ayesha Khan",
    "confirm",
    "My router is not working",
    "urgent",
    "Ayesha Khan",
    "yes",
    "What are your opening hours?",
    "talk to a human",
    "are you there?",
    "resume",
    "thank you",
]


def _reply_text(payload: dict) -> str:
    if payload["type"] == "text":
        return payload["text"]["body"]
    if payload["type"] == "template":
        return f"[template: {payload['template']['name']}]"
    if payload["type"] == "interactive":
        body = payload["interactive"]["body"]["text"]
        buttons = payload["interactive"]["action"].get("buttons", [])
        labels = [b["reply"]["title"] for b in buttons]
        return body + (f"  [{' | '.join(labels)}]" if labels else "")
    return json.dumps(payload)


def run_demo() -> None:
    engine = ConversationEngine()
    wa_id = "923001234567"
    now = datetime.now(timezone.utc)
    ids = itertools.count(1)
    print("wappagent demo (simulated transport, no live WhatsApp sending)\n")
    for line in DEMO_SCRIPT:
        now += timedelta(seconds=20)
        payload = make_text_webhook(wa_id, line, f"wamid.demo{next(ids)}", now)
        print(f"customer: {line}")
        for result in engine.handle_webhook(payload, now=now):
            for reply in result.replies:
                print(f"business: {_reply_text(reply)}")
            if result.notes:
                print(f"          ({'; '.join(result.notes)})")
        print()
    print(f"engine stats: {engine.stats}")


def run_interactive() -> None:
    engine = ConversationEngine()
    wa_id = "923001234567"
    ids = itertools.count(1)
    print("Interactive simulator. Type a customer message, Ctrl-D to quit.")
    while True:
        try:
            line = input("customer: ").strip()
        except EOFError:
            break
        if not line:
            continue
        now = datetime.now(timezone.utc)
        payload = make_text_webhook(wa_id, line, f"wamid.cli{next(ids)}", now)
        for result in engine.handle_webhook(payload, now=now):
            for reply in result.replies:
                print(f"business: {_reply_text(reply)}")
            print(f"          [intent={result.intent} state={result.state}]")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="wappagent",
                                 description="WhatsApp business flow simulator")
    ap.add_argument("--interactive", action="store_true",
                    help="type customer messages yourself")
    args = ap.parse_args(argv)
    run_interactive() if args.interactive else run_demo()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
