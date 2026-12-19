from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from test_contact_spoof import BotCase, PHONE
from server.sessions import ACTIVE, TERMINAL, Sessions


class StateTests(BotCase):
    def test_ticket_and_no_plaintext(self):
        self.assertRegex(self.sid, r"^[0-9a-f]{32}$")
        self.assertRegex(self.ticket.code, r"^[0-9]{6}$")
        self.assertEqual(self.ticket.expires_at, self.now + 300)
        self.send(text="VERIFY " + self.ticket.code)
        self.share()
        self.tap(self.buttons()[0])
        for value in (PHONE, "192.0.2.1"):
            self.assertNotIn(value.encode(), self.path.read_bytes())
        with self.store.transaction() as (db, _):
            row = db.execute("SELECT phone,code FROM sessions").fetchone()
            self.assertEqual(row["phone"], self.store.digest("phone", PHONE))
            self.assertIsNone(row["code"])

    def test_terminal_states_and_skipped_steps(self):
        with self.store.transaction() as (db, _):
            for old in TERMINAL:
                for new in ACTIVE + TERMINAL:
                    with self.assertRaises(ValueError):
                        Sessions._move(db, self.sid, old, new)
            with self.assertRaises(ValueError):
                Sessions._move(db, self.sid, "AWAITING_SENDER", "VERIFIED")

    def test_expired_code_link_and_pending(self):
        self.send(text="VERIFY " + self.ticket.code)
        self.now += 300
        self.share()
        self.send(text="/start " + self.sid)
        self.send(text="VERIFY " + self.ticket.code)
        self.share()
        self.assertEqual(self.state(), "EXPIRED")
        self.assertEqual(len(self.sent), 2)

    def test_expired_callback(self):
        self.send(text="/start " + self.sid)
        self.share()
        self.now += 300
        self.tap(self.buttons()[0])
        self.assertEqual(self.state(), "EXPIRED")

    def test_reuse_and_collision(self):
        self.send(text="VERIFY " + self.ticket.code)
        self.share()
        yes, no = self.buttons()
        self.send(text="VERIFY " + self.ticket.code)
        self.share()
        self.assertEqual(len(self.sent), 3)
        self.tap(yes)
        self.tap(no)
        self.tap(yes)
        self.assertEqual(self.state(), "VERIFIED")
        other = (int(self.ticket.code) + 1) % 1000000
        with patch("server.sessions.secrets.randbelow", side_effect=[int(self.ticket.code), other]):
            next_ticket = self.store.start(PHONE, "AppX", "192.0.2.1")
        self.assertNotEqual(next_ticket.code, self.ticket.code)
        self.now += 301
        self.assertEqual(self.state(), "VERIFIED")

    def test_concurrent_confirm_or_deny(self):
        self.send(text="/start " + self.sid)
        self.share()
        def click(button):
            self.tap(button)
            return self.state()

        with patch("server.sessions.logging.getLogger"):
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(click, self.buttons()))
        self.assertEqual(len(set(results)), 1)
        self.assertIn(self.state(), ("VERIFIED", "LOCKED"))
        self.assertEqual(len(self.sent), 3)

    def test_only_matching_session_advances(self):
        other = self.store.start(PHONE, "AppY", "192.0.2.2")
        self.send(text="VERIFY " + other.code)
        self.share()
        self.assertIn("AppY", self.sent[-1]["text"])
        self.tap(self.buttons()[0])
        self.assertEqual(self.store.status(other.session_id), "VERIFIED")
        self.assertEqual(self.state(), "AWAITING_SENDER")
        with self.store.transaction() as (db, _):
            attempts = db.execute("SELECT attempts FROM sessions WHERE id=?", (self.sid,)).fetchone()
            self.assertEqual(attempts[0], 0)
