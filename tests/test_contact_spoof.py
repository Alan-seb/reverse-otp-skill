import json
from pathlib import Path
import tempfile
import unittest

import httpx

from server.sessions import Sessions
from server.telegram_adapter import Telegram

PHONE = "+14155552671"
OTHER = "+442079460018"


class BotCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.sqlite"
        self.now = 1800000000
        self.store = Sessions(self.path, b"k" * 32, bot="sample_bot", clock=lambda: self.now)
        self.ticket = self.store.start(PHONE, "AppX", "192.0.2.1", "India")
        self.sid = self.ticket.session_id
        self.sent, self.updates = [], []
        self.client = httpx.Client(transport=httpx.MockTransport(self.transport))
        self.addCleanup(self.client.close)
        self.bot = Telegram(self.store, "TEST_TOKEN", self.client)

    def transport(self, request):
        data = json.loads(request.content)
        if request.url.path.endswith("/getUpdates"):
            results = [u for u in self.updates if u["update_id"] >= data["offset"]]
            return httpx.Response(200, json={"ok": True, "result": results})
        self.sent.append(data)
        return httpx.Response(200, json={"ok": True, "result": True})

    def send(self, uid=7, chat="private", **fields):
        self.updates.append({"update_id": len(self.updates) + 1, "message": {
            "chat": {"type": chat, "id": uid}, "from": {"id": uid}, "date": self.now, **fields}})
        self.bot.poll()

    def share(self, number=PHONE, user_id=7, uid=7):
        self.send(uid, contact={"phone_number": number, "user_id": user_id})

    def tap(self, data, uid=7):
        self.bot.handle({"callback_query": {"id": "a", "data": data, "from": {"id": uid},
                         "message": {"chat": {"type": "private", "id": uid}}}})

    def buttons(self):
        return [b["callback_data"] for b in self.sent[-1]["reply_markup"]["inline_keyboard"][0]]

    def state(self):
        return self.store.status(self.sid)


class ContactTests(BotCase):
    def test_poll_to_verified(self):
        self.assertEqual(self.ticket.telegram, f"https://t.me/sample_bot?start={self.sid}")
        self.send(text="/start " + self.sid)
        self.assertTrue(self.sent[-1]["reply_markup"]["keyboard"][0][0]["request_contact"])
        self.share("1 (415) 555-2671")
        self.assertEqual(self.state(), "AWAITING_CONFIRM")
        self.tap(self.buttons()[0])
        self.assertEqual(self.state(), "VERIFIED")

    def test_other_or_missing_contact_id(self):
        self.send(text="/start " + self.sid)
        self.share(user_id=99)
        self.share(user_id=None)
        self.share(uid=8, user_id=8)
        self.assertEqual(self.state(), "AWAITING_SENDER")
        self.assertEqual(len(self.sent), 1)

    def test_wrong_number_link_and_code(self):
        for text in ("/start " + self.sid, "VERIFY " + self.ticket.code):
            self.send(text=text)
            self.share(OTHER)
            self.assertEqual(self.state(), "AWAITING_SENDER")

    def test_fallback_requires_contact(self):
        self.send(text="VERIFY " + self.ticket.code)
        self.assertEqual(self.state(), "AWAITING_SENDER")
        self.share()
        self.tap(self.buttons()[0])
        self.assertEqual(self.state(), "VERIFIED")

    def test_no_groups_or_unknown_formats(self):
        self.send(chat="group", text="/start " + self.sid)
        for text in ("hello", "VERIFY 123", "VERIFY 1234567", "/start"):
            self.send(text=text)
        self.assertFalse(self.sent)

    def test_delayed_manual_message_cannot_claim_new_session(self):
        self.send(text="VERIFY " + self.ticket.code, date=self.now - 1)
        self.share()
        self.assertEqual(self.state(), "AWAITING_SENDER")
        self.send(text="/start " + self.sid)
        self.send(contact={"phone_number": PHONE, "user_id": 7}, date=self.now - 1)
        self.assertEqual(self.state(), "AWAITING_SENDER")
        self.share()
        self.assertEqual(self.state(), "AWAITING_CONFIRM")

    def test_polling_cli_round_trip(self):
        from contextlib import redirect_stdout
        import io
        from unittest.mock import patch
        from cli.reverse_otp import main

        config = {"REVERSE_OTP_DB": str(self.path), "REVERSE_OTP_HMAC_KEY": "k" * 32,
                  "TELEGRAM_BOT_USERNAME": "sample_bot"}

        def cli(*args):
            stream = io.StringIO()
            with patch.dict("os.environ", config, clear=True), patch("os.umask"), \
                    patch("sys.argv", ["reverse-otp", *args]), redirect_stdout(stream):
                self.assertEqual(main(), 0)
            return stream.getvalue().strip()

        with patch("server.sessions.secrets.randbelow", return_value=123):
            ticket = json.loads(cli("start", "--number", OTHER, "--app", "Test"))
            self.assertEqual(ticket["code"], "000123")
            self.now = ticket["expires_at"] - 300
            sid = ticket["session_id"]
            self.assertEqual(cli("status", sid), "AWAITING_SENDER")
            self.send(text="/start " + sid)
            self.share(OTHER)
            self.assertEqual(cli("status", sid), "AWAITING_CONFIRM")
            self.updates.append({"update_id": 3, "callback_query": {
                "id": "test", "data": self.buttons()[0], "from": {"id": 7},
                "message": {"chat": {"type": "private", "id": 7}}}})
            self.bot.poll()
            self.assertEqual(cli("status", sid), "VERIFIED")
