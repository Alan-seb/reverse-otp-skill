import hmac
import json
import logging
from unittest.mock import patch

import httpx

from server.sessions import Sessions
from server.whatsapp_adapter import WhatsApp
from test_contact_spoof import BotCase, PHONE, OTHER


class WebhookTests(BotCase):
    def setUp(self):
        super().setUp()
        self.secret = "TEST_WEBHOOK_SECRET"
        self.store = Sessions(self.path, b"k" * 32, business=OTHER, clock=lambda: self.now)
        self.wa = WhatsApp(self.store, self.client, phone_id="987", version="v25.0",
                           token="TEST_ACCESS", secret=self.secret, verify_token="TEST_VERIFY")
        self.http = httpx.Client(transport=httpx.WSGITransport(app=self.wa.webhook),
                                 base_url="https://example.test")
        self.addCleanup(self.http.close)

    def message(self, mid="m1", sender=PHONE, button=None):
        msg = {"from": sender[1:], "id": mid, "timestamp": str(self.now)}
        if button:
            msg.update(type="interactive", interactive={"type": "button_reply",
                                                        "button_reply": {"id": button}})
        else:
            msg.update(type="text", text={"body": "VERIFY " + self.ticket.code})
        return msg

    def post(self, *messages, phone_id="987", tamper=False):
        value = {"metadata": {"phone_number_id": phone_id}, "messages": messages}
        body = json.dumps({"object": "whatsapp_business_account", "entry": [
            {"changes": [{"field": "messages", "value": value}]}]}).encode()
        sig = "sha256=" + hmac.digest(self.secret.encode(), body, "sha256").hex()
        return self.http.post("/webhook", content=body + (b" " if tamper else b""),
                              headers={"X-Hub-Signature-256": sig}).status_code

    def reply_buttons(self):
        return [b["reply"]["id"] for b in self.sent[-1]["interactive"]["action"]["buttons"]]

    def test_prefilled_link_and_subscription(self):
        ticket = self.store.start(PHONE, "App", "192.0.2.22")
        self.assertEqual(ticket.whatsapp, f"https://wa.me/{OTHER[1:]}?text=VERIFY%20{ticket.code}")
        url = "/webhook?hub.mode=subscribe&hub.challenge=100&hub.verify_token="
        self.assertEqual(self.http.get(url + "bad").status_code, 403)
        self.assertEqual(self.http.get(url + "TEST_VERIFY").text, "100")

    def test_signature_before_parsing(self):
        with patch("server.whatsapp_adapter.json.loads", side_effect=AssertionError):
            self.assertEqual(self.wa.receive(b"bad", None), 403)
            self.assertEqual(self.post(self.message(), tamper=True), 403)
        self.assertEqual(self.state(), "AWAITING_SENDER")
        self.assertFalse(self.sent)

    def test_sender_and_destination(self):
        self.post(self.message(sender=OTHER))
        self.post(self.message(mid="other"), phone_id="123")
        self.post(dict(self.message(), **{"from": "US.123456789012345"}))
        self.post(dict(self.message(), text={"body": "hello"}))
        self.assertEqual(self.state(), "AWAITING_SENDER")
        self.assertFalse(self.sent)

    def test_signed_button_and_replays(self):
        msg = self.message()
        self.assertEqual(self.post(msg, msg), 200)
        self.post(msg)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["to"], PHONE[1:])
        yes, no = self.reply_buttons()
        self.post(self.message("m2", OTHER, yes))
        self.post(self.message("m3", button=yes), tamper=True)
        self.post(self.message("m1", button=yes))
        self.tap(yes)
        self.assertEqual(self.state(), "AWAITING_CONFIRM")
        self.post(self.message("m3", button=yes))
        self.post(self.message("m4", button=no))
        self.assertEqual(self.state(), "VERIFIED")

    def test_duplicate_wrong_code_charged_once(self):
        wrong = (int(self.ticket.code) + 1) % 1000000
        msg = dict(self.message(), text={"body": f"VERIFY {wrong:06d}"})
        for _ in range(8):
            self.post(msg)
        with self.store.transaction() as (db, _):
            self.assertEqual(db.execute("SELECT attempts FROM sessions").fetchone()[0], 1)

    def test_old_and_pre_session_messages(self):
        for i, delta in enumerate((86400, 1)):
            self.post(dict(self.message(str(i)), timestamp=str(self.now - delta)))
        self.assertFalse(self.sent)
        self.assertEqual(self.state(), "AWAITING_SENDER")

    def test_delivery_failure(self):
        with patch.object(self.client, "post", side_effect=httpx.ReadTimeout("TEST_ACCESS")):
            with self.assertLogs("server.whatsapp_adapter") as logs:
                self.post(self.message())
        self.assertNotIn("TEST_ACCESS", str(logs.output))
        self.assertEqual(self.state(), "FAILED")
        self.post(self.message("retry"))
        self.assertFalse(self.sent)

    def test_logs_exclude_secrets(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            self.send(text="/start " + self.sid)
            self.post(self.message())
            self.post(self.message("m2", button=self.reply_buttons()[1]))
            # Invoke the actual WSGI handler without an instrumented external client.
            env = {"REQUEST_METHOD": "GET", "PATH_INFO": "/webhook",
                   "QUERY_STRING": "hub.mode=subscribe&hub.challenge=1&hub.verify_token=TEST_VERIFY"}
            self.wa.webhook(env, lambda *_: None)
            with patch.object(self.client, "post", side_effect=httpx.ReadTimeout("TEST_TOKEN")):
                with self.assertRaisesRegex(RuntimeError, "^Telegram request failed$"):
                    self.bot.poll()
        for secret in (self.secret, "TEST_VERIFY", "TEST_ACCESS", "TEST_TOKEN", "k" * 32,
                       self.sid, PHONE, self.ticket.code):
            self.assertNotIn(secret, "\n".join(logs.output))

    def test_negative_button_is_terminal(self):
        self.post(self.message())
        yes, no = self.reply_buttons()
        with self.assertLogs("server.sessions", level="WARNING"):
            self.post(self.message("m2", button=no))
        self.post(self.message("m3", button=yes))
        self.assertEqual(self.state(), "LOCKED")

    def test_expiry_before_button(self):
        self.post(self.message())
        self.now += 300
        self.post(self.message("m2", button=self.reply_buttons()[0]))
        self.assertEqual(self.state(), "EXPIRED")
