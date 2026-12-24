"""Labelled evaluation. Run from the repo root:

    python3 eval/run_eval.py

Measures, on simulated transport only:
1. Intent accuracy + macro-F1 on data/labelled_messages.json,
   against a naive first-keyword baseline.
2. Flow completion in scripted multi-turn conversations.
3. Duplicate webhook delivery handling (idempotency).
"""
from __future__ import annotations

import itertools
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from wappagent.engine import ConversationEngine          # noqa: E402
from wappagent.intent import INTENTS, detect_intent, naive_baseline_intent  # noqa: E402
from wappagent.parser import make_text_webhook            # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
T0 = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)


def score(predict, rows):
    correct = sum(predict(r["text"]) == r["intent"] for r in rows)
    f1s = []
    for intent in INTENTS:
        tp = sum(predict(r["text"]) == intent == r["intent"] for r in rows)
        fp = sum(predict(r["text"]) == intent != r["intent"] for r in rows)
        fn = sum(predict(r["text"]) != intent == r["intent"] for r in rows)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(2 * precision * recall / (precision + recall)
                   if precision + recall else 0.0)
    return correct / len(rows), sum(f1s) / len(f1s)


def run_conversation(messages, wa_id="923001234567"):
    engine = ConversationEngine()
    now, ids, last = T0, itertools.count(1), None
    for text in messages:
        now += timedelta(seconds=30)
        payload = make_text_webhook(wa_id, text, f"wamid.eval{next(ids)}", now)
        last = engine.handle_webhook(payload, now=now)[0]
    return engine, last


def flow_scenarios():
    scenarios = []
    items = ["pizzas", "burgers", "coffee cups", "notebooks", "phone cases",
             "cakes", "sandwiches", "water bottles", "t-shirts", "chairs",
             "desk lamps", "headphones"]
    for i, item in enumerate(items):
        if i % 3 == 0:      # details spread over turns
            msgs = ["I want to place an order", item, str(i + 1),
                    "my name is Test User", "address is 10 Main Street", "yes"]
        elif i % 3 == 1:    # quantity + item in the first message
            msgs = [f"I want to order {i + 2} {item}", "Test User",
                    "22 Garden Road, Block B", "confirm"]
        else:               # invalid quantity first, then corrected
            msgs = ["order please", item, "a few", "3", "Test User",
                    "5 River Avenue", "yes"]
        scenarios.append((f"order-{i}", msgs))
    services = ["haircut", "dental checkup", "consultation", "car service",
                "facial", "eye test", "physiotherapy", "manicure",
                "blood test", "massage", "tutoring session", "repair visit"]
    for i, service in enumerate(services):
        if i % 2 == 0:
            msgs = [f"Book an appointment for a {service}", "tomorrow",
                    "3pm", "Test User", "yes"]
        else:
            msgs = ["I need an appointment", service, "2026-12-30",
                    "11:30", "my name is Test User", "confirm"]
        scenarios.append((f"appointment-{i}", msgs))
    issues = ["my router is not working", "the screen is broken",
              "my parcel is damaged", "I got the wrong item",
              "the app shows an error", "my bill is wrong",
              "the delivery never arrived", "my account is locked",
              "the printer is not working", "I need a refund",
              "the tap is leaking", "my order is missing"]
    for i, issue in enumerate(issues):
        urgency = ["urgent", "normal", "low"][i % 3]
        msgs = [f"I have a problem: {issue}", urgency, "Test User", "yes"] \
            if i % 2 == 0 else ["support please", issue, urgency,
                                "Test User", "confirm"]
        scenarios.append((f"support-{i}", msgs))
    return scenarios


def main() -> int:
    rows = json.loads((ROOT / "data" / "labelled_messages.json").read_text())
    acc, f1 = score(lambda t: detect_intent(t).intent, rows)
    b_acc, b_f1 = score(naive_baseline_intent, rows)
    errors = [(r["text"], r["intent"], detect_intent(r["text"]).intent)
              for r in rows if detect_intent(r["text"]).intent != r["intent"]]

    scenarios = flow_scenarios()
    completed, failed = 0, []
    for name, msgs in scenarios:
        engine, last = run_conversation(msgs)
        if last and last.completed and engine.stats["completed_flows"] == 1:
            completed += 1
        else:
            failed.append(name)

    # Duplicate delivery: every message of an order flow delivered twice.
    engine = ConversationEngine()
    now, dup_flagged, replies_first, replies_dup = T0, 0, 0, 0
    script = ["I want to order 2 pizzas", "Test User",
              "address is 10 Main Street", "yes"]
    for i, text in enumerate(script):
        now += timedelta(seconds=30)
        payload = make_text_webhook("923001234567", text, f"wamid.dup{i}", now)
        first = engine.handle_webhook(payload, now=now)[0]
        again = engine.handle_webhook(payload, now=now)[0]
        replies_first += len(first.replies)
        replies_dup += len(again.replies)
        dup_flagged += int(again.duplicate)

    print(f"Labelled messages: {len(rows)} across {len(INTENTS)} intents")
    print(f"Intent (rule-based): accuracy={acc:.3f} macro-F1={f1:.3f}")
    print(f"Intent (naive keyword baseline): accuracy={b_acc:.3f} macro-F1={b_f1:.3f}")
    print(f"Intent errors ({len(errors)}):")
    for text, gold, pred in errors:
        print(f"  gold={gold:<12} pred={pred:<12} {text!r}")
    print(f"Flow completion: {completed}/{len(scenarios)} "
          f"= {completed / len(scenarios):.3f} scripted cooperative conversations")
    if failed:
        print(f"  incomplete: {failed}")
    print(f"Duplicate deliveries: {dup_flagged}/{len(script)} flagged duplicate, "
          f"{replies_dup} replies on redelivery (first delivery: {replies_first}), "
          f"flows completed once: {engine.stats['completed_flows']}")
    summary = {
        "labelled_messages": len(rows), "accuracy": round(acc, 3),
        "macro_f1": round(f1, 3), "baseline_accuracy": round(b_acc, 3),
        "baseline_macro_f1": round(b_f1, 3),
        "flow_completed": completed, "flow_total": len(scenarios),
        "flow_rate": round(completed / len(scenarios), 3),
        "duplicates_flagged": dup_flagged, "duplicate_replies": replies_dup,
    }
    print("JSON:", json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
