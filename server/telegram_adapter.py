"""Single long-polling worker for private Telegram chats."""
import logging
import re
import time

import httpx

from . import ratelimit
from .sessions import TTL, Prompt, normalize

CONTACT = {
    "keyboard": [[{"text": "Share my number", "request_contact": True}]],
    "resize_keyboard": True, "one_time_keyboard": True,
}


def _safe_log(record):
    # HTTPX includes the token-bearing request URL at INFO level.
    return "api.telegram.org" not in record.getMessage()


class Telegram:
    def __init__(self, store, token, client):
        if not re.fullmatch(r"[A-Za-z0-9:_-]+", token):
            raise ValueError("Invalid Telegram token format")
        logging.getLogger("httpx").addFilter(_safe_log)
        self.store, self.client = store, client
        self._base = f"https://api.telegram.org/bot{token}/"
        self.offset = 0

    def _call(self, method, **body):
        try:
            response = self.client.post(self._base + method, json=body, timeout=35)
            response.raise_for_status()
            data = response.json()
            if data["ok"]:
                return data["result"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            pass
        raise RuntimeError("Telegram request failed")

    def _process(self, message, actor, callback):
        store = self.store
        text = message.get("text", "")
        start = re.fullmatch(r"/start ([0-9a-f]{32})", text)
        manual = re.fullmatch(r"VERIFY ([0-9]{6})", text)
        contact = message.get("contact")
        button = re.fullmatch(r"(yes|no):([0-9a-f]{32})", callback.get("data", ""))
        if not (start or manual or contact or button):
            return None
        with store.transaction() as (db, now):
            if not ratelimit.sender(db, now, actor):
                return None
            if callback:
                return bool(button and store._respond(db, actor, *button.groups()))
            sent = message.get("date", now)
            if not now - TTL < sent <= now + 30:
                return None
            if start or manual:
                sid = start[1] if start else None
                code = store.digest("code", manual[1]) if manual else None
                db.execute("DELETE FROM pending WHERE actor=?", (actor,))
                if sid and not db.execute("""SELECT 1 FROM sessions WHERE id=?
                                         AND state='AWAITING_SENDER'""", (sid,)).fetchone():
                    return None
                db.execute("INSERT INTO pending VALUES (?,?,?,?)", (actor, sid, code, sent + TTL))
                return CONTACT
            pending = db.execute("SELECT * FROM pending WHERE actor=?", (actor,)).fetchone()
            if not pending or contact.get("user_id") != message["from"]["id"]:
                return None
            started = pending["expires"] - TTL
            if sent < started:
                return None
            db.execute("DELETE FROM pending WHERE actor=?", (actor,))
            try:
                number = normalize(contact.get("phone_number"))
            except ValueError:
                return None
            return store._match(db, now, actor, number, sid=pending["sid"],
                                code=pending["code"], sent=started)

    def handle(self, update):
        callback = update.get("callback_query", {})
        message = (callback or update).get("message", {})
        user = (callback or message).get("from", {})
        uid = user.get("id")
        chat = message.get("chat", {})
        if (type(uid) is not int or user.get("is_bot") or chat.get("type") != "private"
                or chat.get("id") != uid):
            return
        actor = self.store.digest("telegram", str(uid))
        result = self._process(message, actor, callback)
        if callback:
            if result:
                self._call("answerCallbackQuery", callback_query_id=callback["id"],
                           text="Confirmed" if callback["data"].startswith("yes:") else "Locked")
        elif result is CONTACT:
            self._call("sendMessage", chat_id=uid, text="Share your own contact to continue.",
                       reply_markup=CONTACT)
        elif isinstance(result, Prompt):
            buttons = [{"text": title, "callback_data": f"{action}:{result.challenge}"}
                       for action, title in (("yes", "Confirm"), ("no", "Not me"))]
            try:
                self._call("sendMessage", chat_id=uid, text=result.text,
                           reply_markup={"inline_keyboard": [buttons]})
            except RuntimeError:
                self.store.delivery_failed(result)
                raise

    def poll(self):
        updates = self._call("getUpdates", timeout=25, offset=self.offset,
                             allowed_updates=["message", "callback_query"])
        for update in updates:
            try:
                self.handle(update)
            except RuntimeError:
                # A rejected bot reply must not starve the rest of the queue.
                logging.getLogger(__name__).warning("Telegram response delivery failed")
            self.offset = update["update_id"] + 1

    def run(self):
        while True:
            try:
                self.poll()
            except RuntimeError:
                logging.getLogger(__name__).warning("Telegram unavailable. Retrying in 5 seconds.")
                time.sleep(5)
