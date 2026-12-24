import unittest

from wappagent import replies

TO = "923001234567"


class TestReplies(unittest.TestCase):
    def test_text_shape(self):
        p = replies.text_reply(TO, "Hello")
        self.assertEqual(p["messaging_product"], "whatsapp")
        self.assertEqual(p["recipient_type"], "individual")
        self.assertEqual(p["to"], TO)
        self.assertEqual(p["type"], "text")
        self.assertEqual(p["text"]["body"], "Hello")

    def test_text_empty_and_too_long_rejected(self):
        with self.assertRaises(ValueError):
            replies.text_reply(TO, "   ")
        with self.assertRaises(ValueError):
            replies.text_reply(TO, "x" * 4097)

    def test_bad_recipient_rejected(self):
        with self.assertRaises(ValueError):
            replies.text_reply("+92 300 1234567", "Hello")

    def test_template_with_parameters(self):
        p = replies.template_reply(TO, "order_update", parameters=("Ayesha", "42"))
        self.assertEqual(p["type"], "template")
        params = p["template"]["components"][0]["parameters"]
        self.assertEqual([x["text"] for x in params], ["Ayesha", "42"])
        self.assertEqual(p["template"]["language"]["code"], "en_US")

    def test_template_without_parameters(self):
        p = replies.template_reply(TO, "reengagement")
        self.assertNotIn("components", p["template"])

    def test_buttons_shape_and_limits(self):
        p = replies.button_reply(TO, "Choose", [("a", "One"), ("b", "Two")])
        buttons = p["interactive"]["action"]["buttons"]
        self.assertEqual(buttons[0]["reply"], {"id": "a", "title": "One"})
        with self.assertRaises(ValueError):
            replies.button_reply(TO, "Choose",
                                 [(str(i), "x") for i in range(4)])
        with self.assertRaises(ValueError):
            replies.button_reply(TO, "Choose", [("a", "x" * 21)])

    def test_list_shape_and_limits(self):
        p = replies.list_reply(TO, "Pick", "Services",
                               [("s1", "Haircut"), ("s2", "Facial")])
        rows = p["interactive"]["action"]["sections"][0]["rows"]
        self.assertEqual(len(rows), 2)
        with self.assertRaises(ValueError):
            replies.list_reply(TO, "Pick", "Services",
                               [(str(i), "x") for i in range(11)])


if __name__ == "__main__":
    unittest.main()
