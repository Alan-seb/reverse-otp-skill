"""SQLite is the authority for expiry, sender binding and single use."""
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
import hmac
import ipaddress
import logging
import re
import secrets
import sqlite3
import time

import phonenumbers

from . import ratelimit

TTL = 300
ACTIVE = ("CREATED", "AWAITING_SENDER", "AWAITING_CONFIRM")
NEXT = {
    "CREATED": "AWAITING_SENDER",
    "AWAITING_SENDER": "AWAITING_CONFIRM",
    "AWAITING_CONFIRM": "VERIFIED",
}
ABORT = ("FAILED", "LOCKED", "EXPIRED")
TERMINAL = (*ABORT, "VERIFIED")
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, phone TEXT NOT NULL, code TEXT,
    app TEXT NOT NULL, created_ip TEXT NOT NULL, region TEXT NOT NULL,
    created INTEGER NOT NULL, expires INTEGER NOT NULL, state TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, actor TEXT, challenge TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS phone_state ON sessions(phone,state);
CREATE INDEX IF NOT EXISTS expiry ON sessions(state,expires);
CREATE TABLE IF NOT EXISTS pending (
    actor TEXT PRIMARY KEY, sid TEXT, code TEXT, expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS pending_expiry ON pending(expires);
"""


def normalize(number):
    if not isinstance(number, str) or not re.fullmatch(r"\+?[0-9 ()-]{6,32}", number):
        raise ValueError("Invalid international phone number")
    try:
        parsed = phonenumbers.parse("+" + number.removeprefix("+"), None)
    except phonenumbers.NumberParseException:
        raise ValueError("Invalid international phone number") from None
    if not phonenumbers.is_valid_number(parsed):
        raise ValueError("Invalid international phone number")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def label(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 64 or not value.isprintable():
        raise ValueError("Invalid app or region")
    return value.strip()


@dataclass(frozen=True)
class Ticket:
    session_id: str = field(repr=False)
    code: str = field(repr=False)
    expires_at: int
    telegram: str | None = field(repr=False)
    whatsapp: str | None = field(repr=False)


@dataclass(frozen=True)
class Prompt:
    text: str = field(repr=False)
    challenge: str = field(repr=False)


class Sessions:
    def __init__(self, path, key, *, bot=None, business=None, clock=time.time):
        if len(key) < 32:
            raise ValueError("Use a random HMAC key of at least 32 bytes")
        if bot and not re.fullmatch(r"[A-Za-z0-9_]{5,32}", bot):
            raise ValueError("Invalid Telegram bot username")
        self.path, self._key, self.clock = path, key, clock
        self.bot, self.business = bot, normalize(business) if business else None
        with closing(sqlite3.connect(path)) as db:
            db.executescript(SCHEMA + ratelimit.SCHEMA)

    def digest(self, purpose, value):
        return hmac.digest(self._key, f"{purpose}\0{value}".encode(), "sha256").hex()

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            now = int(self.clock())
            db.execute("""UPDATE sessions SET state='EXPIRED', code=NULL,
                       actor=NULL, challenge=NULL WHERE expires<=?
                       AND state IN ('CREATED','AWAITING_SENDER','AWAITING_CONFIRM')""", (now,))
            db.execute("DELETE FROM pending WHERE expires<=?", (now,))
            yield db, now

    @staticmethod
    def _move(db, sid, old, new):
        if old not in ACTIVE or (new != NEXT[old] and new not in ABORT):
            raise ValueError("Invalid transition")
        clear = ", code=NULL, actor=NULL, challenge=NULL" if new in TERMINAL else ""
        return db.execute(f"UPDATE sessions SET state=?{clear} WHERE id=? AND state=?",
                          (new, sid, old)).rowcount == 1

    def start(self, number, app, created_ip, region="an unknown region"):
        if not isinstance(number, str) or not number.startswith("+"):
            raise ValueError("Include the international prefix +")
        phone = self.digest("phone", normalize(number))
        ip = self.digest("ip", str(ipaddress.ip_address(created_ip)))
        app, region = label(app), label(region)
        sid = secrets.token_hex(16)
        with self.transaction() as (db, now):
            ratelimit.create(db, now, phone, ip)
            db.execute("DELETE FROM reserved WHERE until<=?", (now,))
            # A consumed code stays reserved for this number through the rate window.
            for _ in range(16):
                code = f"{secrets.randbelow(1000000):06d}"
                tag = self.digest("code", code)
                reservation = self.digest("reserve", phone + tag)
                if db.execute("INSERT OR IGNORE INTO reserved VALUES (?,?)",
                              (reservation, now + 3600)).rowcount:
                    break
            else:
                raise RuntimeError("Could not allocate a unique code")
            db.execute("""INSERT INTO sessions
                (id,phone,code,app,created_ip,region,created,expires,state)
                VALUES (?,?,?,?,?,?,?,?,'CREATED')""",
                       (sid, phone, tag, app, ip, region, now, now + TTL))
            self._move(db, sid, "CREATED", "AWAITING_SENDER")
        return Ticket(sid, code, now + TTL,
                      f"https://t.me/{self.bot}?start={sid}" if self.bot else None,
                      f"https://wa.me/{self.business[1:]}?text=VERIFY%20{code}" if self.business else None)

    def status(self, sid):
        with self.transaction() as (db, _):
            row = db.execute("SELECT state FROM sessions WHERE id=?", (sid,)).fetchone()
            return row["state"] if row else None

    def _match(self, db, now, actor, number, *, sid=None, code=None, sent=None):
        phone = self.digest("phone", number)
        if not ratelimit.number(db, now, phone):
            return None
        if sid:
            rows = db.execute("SELECT * FROM sessions WHERE id=? AND state='AWAITING_SENDER'",
                              (sid,)).fetchall()
        else:
            rows = db.execute("SELECT * FROM sessions WHERE phone=? AND state='AWAITING_SENDER'",
                              (phone,)).fetchall()
        if sent is not None:
            rows = [row for row in rows if row["created"] <= sent]
        for row in rows:
            if not hmac.compare_digest(row["phone"], phone):
                continue
            if sid is None and not hmac.compare_digest(row["code"], code):
                continue
            challenge = secrets.token_hex(16)
            self._move(db, row["id"], "AWAITING_SENDER", "AWAITING_CONFIRM")
            db.execute("UPDATE sessions SET actor=?, challenge=?, code=NULL WHERE id=?",
                       (actor, challenge, row["id"]))
            minutes = (now - row["created"]) // 60
            when = f"{minutes} min ago" if minutes else "just now"
            prefix = phonenumbers.parse(number).country_code
            national = number[len(str(prefix)) + 1:]
            suffix = national[-min(5, len(national) - 1):]
            text = (f"Verify +{prefix} ••••• {suffix} for {row['app']}? "
                    f"Requested {when} from {row['region']}. "
                    "If you didn't ask for this, ignore it.")
            return Prompt(text, challenge)
        # A manual miss cannot identify one session. Charge all outstanding
        # requests for the authenticated number, never an unrelated number.
        for row in rows:
            db.execute("UPDATE sessions SET attempts=attempts+1 WHERE id=?", (row["id"],))
            if row["attempts"] + 1 >= 5:
                self._move(db, row["id"], "AWAITING_SENDER", "LOCKED")
        return None

    def _respond(self, db, actor, action, challenge):
        row = db.execute("""SELECT id,actor FROM sessions
                          WHERE challenge=? AND state='AWAITING_CONFIRM'""", (challenge,)).fetchone()
        if not row or not hmac.compare_digest(row["actor"], actor):
            return False
        state = {"yes": "VERIFIED", "no": "LOCKED"}.get(action)
        if not state:
            return False
        self._move(db, row["id"], "AWAITING_CONFIRM", state)
        if state == "LOCKED":
            logging.getLogger(__name__).warning("reverse-otp: user selected Not me; session locked")
        return True

    def delivery_failed(self, prompt):
        with self.transaction() as (db, _):
            row = db.execute("SELECT id FROM sessions WHERE challenge=?", (prompt.challenge,)).fetchone()
            if row:
                self._move(db, row["id"], "AWAITING_CONFIRM", "FAILED")
