import itertools
import unittest
from datetime import datetime, timedelta, timezone

from wappagent.engine import ConversationEngine, CustomerServiceWindowClosed
from wappagent.parser import InboundMessage, StatusUpdate, make_text_webhook

T0 = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)
WA = "923001234567"


class Harness:
    def __init__(self, engine=None):
        self.engine = engine or ConversationEngine()
        self.now = T0
        self.ids = itertools.count(1)

    def send(self, text, wa_id=WA, advance=timedelta(seconds=30)):
        self.now += advance
        payload = make_text_webhook(wa_id, text, f"wamid.t{next(self.ids)}",
                                    self.now)
        return self.engine.handle_webhook(payload, now=self.now)[0]

    def body(self, result):
        return result.replies[0]["text"]["body"]


class TestFlows(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def test_order_flow_completes(self):
        self.h.send("I want to order 2 pizzas")
        self.h.send("My name is Ayesha Khan")
        confirm = self.h.send("Address is 44 Lake Road, Block C")
        self.assertEqual(confirm.state, "confirm")
        done = self.h.send("yes")
        self.assertTrue(done.completed)
        self.assertIn("ORDER-0001", self.h.body(done))
        session = self.h.engine.sessions[WA]
        self.assertEqual(session.completed[0]["slots"]["item"], "pizzas")
        self.assertEqual(session.completed[0]["slots"]["quantity"], "2")

    def test_order_step_by_step(self):
        self.assertIn("order", self.h.body(self.h.send("place an order")))
        self.assertIn("How many", self.h.body(self.h.send("burgers")))
        self.h.send("3")
        self.h.send("Test User")
        self.assertEqual(self.h.send("10 Main Street").state, "confirm")
        self.assertTrue(self.h.send("confirm").completed)

    def test_invalid_quantity_reprompts(self):
        self.h.send("order please")
        self.h.send("pizzas")
        again = self.h.send("a few")
        self.assertIn("How many", self.h.body(again))
        self.assertEqual(again.state, "in_flow")

    def test_appointment_multi_slot_first_message(self):
        result = self.h.send(
            "Book an appointment for a haircut tomorrow at 3pm")
        self.assertIn("name", self.h.body(result).lower())
        confirm = self.h.send("Test User")
        self.assertEqual(confirm.state, "confirm")
        slots = self.h.engine.sessions[WA].slots
        self.assertEqual((slots["service"], slots["date"], slots["time"]),
                         ("haircut", "tomorrow", "3pm"))

    def test_invalid_date_reprompts(self):
        self.h.send("I need an appointment")
        self.h.send("haircut")
        again = self.h.send("someday soon")
        self.assertIn("date", self.h.body(again).lower())

    def test_support_flow_with_issue_from_opener(self):
        result = self.h.send("My router is not working")
        self.assertEqual(result.replies[0]["type"], "interactive")  # urgency
        self.h.send("urgent")
        self.assertEqual(self.h.send("Test User").state, "confirm")
        self.assertTrue(self.h.send("yes").completed)

    def test_cancel_mid_flow(self):
        self.h.send("I want to order 2 pizzas")
        result = self.h.send("cancel")
        self.assertEqual(result.state, "idle")
        self.assertEqual(self.h.engine.sessions[WA].slots, {})

    def test_confirm_no_cancels(self):
        self.h.send("I want to order 2 pizzas")
        self.h.send("Test User")
        self.h.send("10 Main Street")
        result = self.h.send("no")
        self.assertFalse(result.completed)
        self.assertEqual(result.state, "idle")

    def test_confirm_garbage_reasks(self):
        self.h.send("I want to order 2 pizzas")
        self.h.send("Test User")
        self.h.send("10 Main Street")
        result = self.h.send("maybe later")
        self.assertEqual(result.state, "confirm")
        self.assertTrue(self.h.send("yes").completed)

    def test_info_intents(self):
        self.assertIn("9am", self.h.body(self.h.send("What are your opening hours?")))
        self.assertIn("Market Street",
                      self.h.body(self.h.send("Where are you located?")))
        self.assertIn("quote", self.h.body(self.h.send("How much is a pizza?")))

    def test_unknown_gets_menu(self):
        result = self.h.send("asdf qwer")
        self.assertEqual(result.replies[0]["type"], "interactive")
        self.assertEqual(result.state, "idle")

    def test_sessions_isolated(self):
        self.h.send("I want to order 2 pizzas", wa_id=WA)
        other = self.h.send("Hello", wa_id="923009999999")
        self.assertEqual(other.state, "idle")
        self.assertEqual(self.h.engine.sessions[WA].state, "in_flow")

    def test_interactive_button_starts_flow(self):
        msg = InboundMessage("wamid.btn", WA, T0, "interactive",
                             text="Place order", reply_id="flow_order")
        result = self.h.engine.handle_message(msg, now=T0)
        self.assertEqual((result.state, result.flow), ("in_flow", "order"))

    def test_urgency_button(self):
        self.h.send("support please")
        self.h.send("the app shows an error")
        msg = InboundMessage("wamid.urg", WA, self.h.now, "interactive",
                             text="Urgent", reply_id="urgency_urgent")
        self.h.engine.handle_message(msg, now=self.h.now)
        self.assertEqual(self.h.engine.sessions[WA].slots["urgency"], "urgent")


class TestHandoffAndExpiry(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def test_human_handoff_pauses_bot(self):
        result = self.h.send("talk to a human")
        self.assertTrue(result.handed_off)
        paused = self.h.send("are you there?")
        self.assertEqual(paused.replies, [])
        resumed = self.h.send("resume")
        self.assertEqual(resumed.state, "idle")
        self.assertTrue(resumed.replies)

    def test_human_mid_flow(self):
        self.h.send("I want to order 2 pizzas")
        result = self.h.send("I want a real person")
        self.assertTrue(result.handed_off)
        self.assertEqual(self.h.engine.sessions[WA].slots, {})

    def test_unknown_streak_hands_off(self):
        self.h.send("asdf")
        self.h.send("qwer")
        result = self.h.send("zxcv")
        self.assertTrue(result.handed_off)

    def test_session_expiry_resets_flow(self):
        self.h.send("I want to order 2 pizzas")
        result = self.h.send("Hello", advance=timedelta(minutes=31))
        self.assertTrue(result.session_expired)
        self.assertEqual(result.state, "idle")
        self.assertIn("expired", self.h.body(result))

    def test_session_not_expired_within_ttl(self):
        self.h.send("I want to order 2 pizzas")
        result = self.h.send("Test User", advance=timedelta(minutes=29))
        self.assertFalse(result.session_expired)
        self.assertEqual(result.state, "in_flow")

    def test_handoff_expires(self):
        self.h.send("talk to a human")
        result = self.h.send("Hello", advance=timedelta(hours=4, minutes=1))
        self.assertFalse(result.handed_off)
        self.assertTrue(result.replies)


class TestWindowAndIdempotency(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def test_window_open_inside_24h(self):
        self.h.send("Hello")
        payload = self.h.engine.proactive_message(
            WA, "Your order is ready", self.h.now + timedelta(hours=23))
        self.assertEqual(payload["type"], "text")

    def test_window_closed_requires_template(self):
        self.h.send("Hello")
        late = self.h.now + timedelta(hours=25)
        with self.assertRaises(CustomerServiceWindowClosed):
            self.h.engine.proactive_message(WA, "Promo!", late)
        payload = self.h.engine.proactive_message(
            WA, "Promo!", late, template_name="promo",
            template_params=("Ayesha",))
        self.assertEqual(payload["type"], "template")

    def test_no_session_window_closed(self):
        self.assertFalse(self.h.engine.window_open("923000000000", T0))
        with self.assertRaises(CustomerServiceWindowClosed):
            self.h.engine.proactive_message("923000000000", "Hi", T0)

    def test_delayed_webhook_gets_template(self):
        payload = make_text_webhook(WA, "Hello", "wamid.old", T0)
        result = self.h.engine.handle_webhook(
            payload, now=T0 + timedelta(hours=25))[0]
        self.assertFalse(result.window_open)
        self.assertEqual(result.replies[0]["type"], "template")

    def test_duplicate_delivery_ignored(self):
        payload = make_text_webhook(WA, "I want to order 2 pizzas",
                                    "wamid.dup", T0)
        first = self.h.engine.handle_webhook(payload, now=T0)[0]
        again = self.h.engine.handle_webhook(payload, now=T0)[0]
        self.assertTrue(first.replies)
        self.assertTrue(again.duplicate)
        self.assertEqual(again.replies, [])
        self.assertEqual(self.h.engine.stats["duplicates"], 1)

    def test_duplicate_does_not_advance_flow(self):
        script = ["I want to order 2 pizzas", "Test User",
                  "10 Main Street", "yes"]
        completed = 0
        for i, text in enumerate(script):
            payload = make_text_webhook(WA, text, f"wamid.s{i}",
                                        T0 + timedelta(minutes=i))
            for _ in range(2):  # every delivery duplicated
                result = self.h.engine.handle_webhook(
                    payload, now=T0 + timedelta(minutes=i))[0]
                completed += int(result.completed)
        self.assertEqual(completed, 1)
        self.assertEqual(len(self.h.engine.sessions[WA].completed), 1)

    def test_dedupe_capacity_evicts_oldest(self):
        engine = ConversationEngine(dedupe_capacity=2)
        for i in range(3):
            engine.handle_webhook(
                make_text_webhook(WA, "Hello", f"wamid.c{i}", T0), now=T0)
        # Oldest id was evicted, so its redelivery is processed again.
        result = engine.handle_webhook(
            make_text_webhook(WA, "Hello", "wamid.c0", T0), now=T0)[0]
        self.assertFalse(result.duplicate)

    def test_status_dedupe(self):
        status = StatusUpdate("wamid.9", WA, "delivered", T0)
        self.assertTrue(self.h.engine.handle_status(status))
        self.assertFalse(self.h.engine.handle_status(status))
        read = StatusUpdate("wamid.9", WA, "read", T0)
        self.assertTrue(self.h.engine.handle_status(read))


if __name__ == "__main__":
    unittest.main()
