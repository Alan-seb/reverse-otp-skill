from test_contact_spoof import BotCase, PHONE


class RelayTests(BotCase):
    def test_context_binding_and_explicit_tap(self):
        self.send(text="VERIFY " + self.ticket.code)
        self.now += 125
        self.share()
        text = self.sent[-1]["text"]
        for fragment in ("AppX", "2 min ago", "India", "••••• 52671", "ignore"):
            self.assertIn(fragment, text)
        self.assertNotIn(PHONE, text)
        yes, _ = self.buttons()
        self.tap(yes, uid=8)
        self.tap("yes:" + self.sid)
        self.assertEqual(self.state(), "AWAITING_CONFIRM")
        self.tap(yes)
        self.assertEqual(self.state(), "VERIFIED")

    def test_not_me_locks_and_logs(self):
        self.send(text="/start " + self.sid)
        self.share()
        yes, no = self.buttons()
        with self.assertLogs("server.sessions", level="WARNING") as logs:
            self.tap(no)
        self.assertIn("Not me", logs.output[0])
        self.tap(yes)
        self.assertEqual(self.state(), "LOCKED")
