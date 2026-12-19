from concurrent.futures import ThreadPoolExecutor

from test_contact_spoof import BotCase, PHONE, OTHER
from server.ratelimit import RateLimited


class LimitTests(BotCase):
    def test_five_wrong_codes(self):
        wrong = (int(self.ticket.code) + 1) % 1000000
        for i in range(5):
            self.assertEqual(self.state(), "AWAITING_SENDER")
            self.send(text=f"VERIFY {wrong:06d}")
            self.share()
        self.send(text="VERIFY " + self.ticket.code)
        self.share()
        self.assertEqual(self.state(), "LOCKED")

    def test_wrong_number_deep_link_cap(self):
        for i in range(5):
            self.send(text="/start " + self.sid)
            self.share(OTHER)
        self.assertEqual(self.state(), "LOCKED")

    def test_sender_and_silent_drop(self):
        for i in range(25):
            self.send(text="VERIFY 012345")
        self.assertEqual(len(self.sent), 20)
        self.now += 60
        self.send(text="VERIFY 012345")
        self.assertEqual(len(self.sent), 21)

    def test_phone_across_ips_concurrent(self):
        def attempt(i):
            try:
                self.store.start("+1 415 555 2671", "AppX", f"192.0.2.{i}")
                return True
            except RateLimited:
                return False
        with ThreadPoolExecutor(5) as pool:
            self.assertEqual(sum(pool.map(attempt, range(10))), 2)
        self.now += 3600
        self.assertTrue(attempt(1))

    def test_ip_across_numbers(self):
        for i in range(29):
            self.store.start(f"+1415555{1000+i}", "AppX", "192.0.2.1")
        with self.assertRaises(RateLimited):
            self.store.start(OTHER, "AppX", "192.0.2.1")

    def test_number_across_sender_ids(self):
        # Different bot actors cannot pool their individual sender limits.
        for i in range(10):
            self.send(uid=i + 1, text="VERIFY 123456")
            self.share(OTHER, user_id=i + 1, uid=i + 1)
        ticket = self.store.start(OTHER, "AppX", "192.0.2.2")
        self.send(uid=21, text="/start " + ticket.session_id)
        self.share(OTHER, user_id=21, uid=21)
        self.assertEqual(self.store.status(ticket.session_id), "AWAITING_SENDER")
        self.now += 60
        self.send(uid=21, text="/start " + ticket.session_id)
        self.share(OTHER, user_id=21, uid=21)
        self.assertEqual(self.store.status(ticket.session_id), "AWAITING_CONFIRM")
