"""Rule-based intent detection with weighted phrase scoring.

Design: phrase matches outweigh single keywords, and a few priority
rules resolve the classic collisions ("cancel my appointment" is a
cancellation, not a booking; "talk to a human about my order" is a
handoff). No ML model, no network: deterministic and unit-testable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

INTENTS = (
    "greeting", "order", "appointment", "support", "pricing",
    "hours", "location", "cancel", "human", "thanks", "goodbye",
    "unknown",
)

# intent -> list of (phrase, weight). Multi-word phrases score higher.
_RULES: dict[str, list[tuple[str, float]]] = {
    "greeting": [("hello", 2), ("hi there", 3), ("hi", 1.5), ("hey", 2),
                 ("good morning", 3), ("good afternoon", 3),
                 ("good evening", 3), ("assalam", 3), ("salam", 2.5)],
    "order": [("place an order", 4), ("place order", 4), ("i want to order", 4),
              ("order", 2.5), ("buy", 2), ("purchase", 2.5),
              ("add to cart", 3), ("checkout", 3), ("deliver", 1.5),
              ("i need", 1), ("get me", 2), ("ordering", 2.5)],
    "appointment": [("book an appointment", 4), ("book appointment", 4),
                    ("appointment", 3), ("book a", 2), ("schedule", 2.5),
                    ("reserve", 2), ("booking", 2), ("slot", 1.5),
                    ("visit", 1), ("book", 1.5)],
    "support": [("not working", 3.5), ("broken", 3), ("problem", 2.5),
                ("issue", 2.5), ("error", 2.5), ("help me", 2.5),
                ("complaint", 3), ("refund", 3), ("damaged", 3),
                ("wrong item", 3.5), ("missing", 2), ("fix", 2),
                ("support", 2.5), ("help", 1.5)],
    "pricing": [("how much", 3.5), ("price", 3), ("cost", 3), ("rates", 2.5),
                ("charges", 2.5), ("fee", 2), ("discount", 2.5),
                ("offer", 1.5), ("quote", 2.5)],
    "hours": [("opening hours", 4), ("what time do you open", 4),
              ("when do you open", 4), ("when do you close", 4),
              ("hours", 2.5), ("open today", 3), ("timing", 2.5),
              ("timings", 2.5), ("open", 1.5), ("close", 1.5)],
    "location": [("where are you", 3.5), ("address", 3), ("location", 3),
                 ("directions", 3), ("how to reach", 3), ("map", 2),
                 ("located", 3), ("branch", 1.5)],
    "cancel": [("cancel", 3.5), ("cancellation", 3.5), ("call off", 3),
               ("drop my", 2), ("never mind", 2), ("stop my", 2.5)],
    "human": [("talk to a human", 4.5), ("human", 3), ("real person", 4),
              ("agent", 2.5), ("representative", 3.5), ("someone real", 4),
              ("customer service", 3), ("call me", 2)],
    "thanks": [("thank you", 3.5), ("thanks", 3), ("thank", 2.5),
               ("great service", 3), ("appreciated", 3), ("shukriya", 3.5)],
    "goodbye": [("goodbye", 3.5), ("bye", 3), ("see you", 3),
                ("that is all", 3), ("that's all", 3), ("done", 1.5)],
}

# If these intents score at all alongside a booking/order intent, they win:
# the user is undoing or escalating, not starting something new.
_PRIORITY = {"human": 1.6, "cancel": 1.5}


@dataclass(frozen=True)
class IntentResult:
    intent: str
    confidence: float            # 0..1, share of total score
    scores: dict[str, float]


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", text.lower())).strip()


def detect_intent(text: str) -> IntentResult:
    norm = f" {_normalize(text)} "
    scores: dict[str, float] = {}
    for intent, rules in _RULES.items():
        total = 0.0
        for phrase, weight in rules:
            if f" {phrase} " in norm or norm.strip() == phrase:
                total += weight
        if total:
            scores[intent] = total * _PRIORITY.get(intent, 1.0)
    if not scores:
        return IntentResult("unknown", 0.0, {})
    best = max(scores, key=lambda k: scores[k])
    confidence = scores[best] / sum(scores.values())
    # A bare greeting word inside a longer request should not win.
    if best == "greeting" and len(scores) > 1:
        others = {k: v for k, v in scores.items() if k != "greeting"}
        best = max(others, key=lambda k: others[k])
        confidence = scores[best] / sum(scores.values())
    return IntentResult(best, round(confidence, 3), scores)


# --- Naive baseline: first single keyword that matches, fixed order. ---
_BASELINE_KEYWORDS = [
    ("greeting", ["hello", "hi", "hey"]),
    ("order", ["order", "buy"]),
    ("appointment", ["appointment", "book"]),
    ("support", ["problem", "help", "broken"]),
    ("pricing", ["price", "cost", "much"]),
    ("hours", ["hours", "open"]),
    ("location", ["where", "address"]),
    ("cancel", ["cancel"]),
    ("human", ["human", "agent"]),
    ("thanks", ["thanks", "thank"]),
    ("goodbye", ["bye"]),
]


def naive_baseline_intent(text: str) -> str:
    words = set(_normalize(text).split())
    for intent, keywords in _BASELINE_KEYWORDS:
        if words & set(keywords):
            return intent
    return "unknown"
