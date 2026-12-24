import unittest
from datetime import datetime, timezone

from wappagent.parser import make_text_webhook, parse_webhook

T0 = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)


def wrap(value):
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "WABA", "changes": [
                {"field": "messages", "value": value}]}]}


class TestParser(unittest.TestCase):
    def test_text_message(self):
        parsed = parse_webhook(make_text_webhook("923001234567", "Hello",
                                                 "wamid.1", T0, name="Ayesha"))
        self.assertEqual(len(parsed.messages), 1)
        msg = parsed.messages[0]
        self.assertEqual((msg.from_wa_id, msg.text, msg.contact_name),
                         ("923001234567", "Hello", "Ayesha"))
        self.assertEqual(msg.timestamp, T0)
        self.assertEqual(parsed.errors, [])

    def test_statuses(self):
        parsed = parse_webhook(wrap({"statuses": [
            {"id": "wamid.9", "recipient_id": "923001234567",
             "status": "delivered", "timestamp": str(int(T0.timestamp()))},
            {"id": "wamid.9", "recipient_id": "923001234567",
             "status": "read", "timestamp": str(int(T0.timestamp()))},
        ]}))
        self.assertEqual([s.status for s in parsed.statuses],
                         ["delivered", "read"])

    def test_failed_status_errors_kept(self):
        parsed = parse_webhook(wrap({"statuses": [
            {"id": "wamid.9", "status": "failed",
             "timestamp": str(int(T0.timestamp())),
             "errors": [{"code": 131047, "title": "window closed"}]}]}))
        self.assertEqual(parsed.statuses[0].errors[0]["code"], 131047)

    def test_interactive_button_reply(self):
        parsed = parse_webhook(wrap({"messages": [{
            "from": "923001234567", "id": "wamid.2",
            "timestamp": str(int(T0.timestamp())), "type": "interactive",
            "interactive": {"type": "button_reply",
                            "button_reply": {"id": "flow_order",
                                             "title": "Place order"}}}]}))
        self.assertEqual(parsed.messages[0].reply_id, "flow_order")
        self.assertEqual(parsed.messages[0].text, "Place order")

    def test_list_reply(self):
        parsed = parse_webhook(wrap({"messages": [{
            "from": "923001234567", "id": "wamid.3",
            "timestamp": str(int(T0.timestamp())), "type": "interactive",
            "interactive": {"type": "list_reply",
                            "list_reply": {"id": "svc_1", "title": "Haircut"}}}]}))
        self.assertEqual(parsed.messages[0].reply_id, "svc_1")

    def test_template_button_reply(self):
        parsed = parse_webhook(wrap({"messages": [{
            "from": "923001234567", "id": "wamid.4",
            "timestamp": str(int(T0.timestamp())), "type": "button",
            "button": {"payload": "YES", "text": "Yes"}}]}))
        self.assertEqual((parsed.messages[0].text, parsed.messages[0].reply_id),
                         ("Yes", "YES"))

    def test_image_caption(self):
        parsed = parse_webhook(wrap({"messages": [{
            "from": "923001234567", "id": "wamid.5",
            "timestamp": str(int(T0.timestamp())), "type": "image",
            "image": {"id": "media1", "caption": "this one is damaged"}}]}))
        self.assertEqual(parsed.messages[0].text, "this one is damaged")

    def test_batched_messages(self):
        payload = make_text_webhook("923001234567", "one", "wamid.a", T0)
        payload["entry"][0]["changes"][0]["value"]["messages"].append(
            {"from": "923009999999", "id": "wamid.b",
             "timestamp": str(int(T0.timestamp())), "type": "text",
             "text": {"body": "two"}})
        parsed = parse_webhook(payload)
        self.assertEqual([m.text for m in parsed.messages], ["one", "two"])

    def test_malformed_payload(self):
        self.assertTrue(parse_webhook("not a dict").errors)
        self.assertTrue(parse_webhook({"object": "page"}).errors)
        self.assertEqual(parse_webhook({}).messages, [])

    def test_message_missing_id_skipped_not_fatal(self):
        payload = make_text_webhook("923001234567", "ok", "wamid.ok", T0)
        payload["entry"][0]["changes"][0]["value"]["messages"].insert(
            0, {"from": "923001234567", "type": "text",
                "text": {"body": "no id"}})
        parsed = parse_webhook(payload)
        self.assertEqual(len(parsed.messages), 1)
        self.assertEqual(len(parsed.errors), 1)

    def test_non_messages_field_ignored(self):
        payload = {"object": "whatsapp_business_account",
                   "entry": [{"changes": [{"field": "account_update",
                                            "value": {}}]}]}
        parsed = parse_webhook(payload)
        self.assertEqual((parsed.messages, parsed.errors), ([], []))


if __name__ == "__main__":
    unittest.main()
