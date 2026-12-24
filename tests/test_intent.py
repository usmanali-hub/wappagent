import json
import unittest
from pathlib import Path

from wappagent.intent import detect_intent, naive_baseline_intent

DATA = Path(__file__).resolve().parent.parent / "data" / "labelled_messages.json"


class TestIntent(unittest.TestCase):
    def test_cancel_beats_appointment(self):
        self.assertEqual(detect_intent("Cancel my appointment").intent, "cancel")

    def test_human_beats_order(self):
        self.assertEqual(
            detect_intent("Talk to a human about my order").intent, "human")

    def test_greeting_inside_request_does_not_win(self):
        self.assertEqual(
            detect_intent("Hello, I want to order 2 pizzas").intent, "order")

    def test_unknown(self):
        result = detect_intent("asdf qwer")
        self.assertEqual((result.intent, result.confidence), ("unknown", 0.0))

    def test_confidence_bounds(self):
        result = detect_intent("How much does it cost?")
        self.assertEqual(result.intent, "pricing")
        self.assertTrue(0 < result.confidence <= 1)

    def test_baseline_collision_that_rules_fix(self):
        # Baseline checks "appointment" before "cancel".
        self.assertEqual(naive_baseline_intent("Cancel my appointment"),
                         "appointment")
        self.assertEqual(detect_intent("Cancel my appointment").intent, "cancel")

    def test_labelled_set_size_and_accuracy(self):
        rows = json.loads(DATA.read_text())
        self.assertGreaterEqual(len(rows), 120)
        correct = sum(detect_intent(r["text"]).intent == r["intent"] for r in rows)
        baseline = sum(naive_baseline_intent(r["text"]) == r["intent"] for r in rows)
        self.assertGreater(correct, baseline)
        self.assertGreaterEqual(correct / len(rows), 0.85)


if __name__ == "__main__":
    unittest.main()
