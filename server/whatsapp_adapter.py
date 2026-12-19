"""Signed WhatsApp Cloud API webhook and interactive reply buttons."""
from contextlib import closing
import hmac
import json
import logging
import re
import sqlite3
from urllib.parse import parse_qs

import httpx

from . import ratelimit
from .sessions import normalize

WINDOW = 86400
MAX_BODY = 1024 * 1024


def objects(items):
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                yield item


def mapping(value):
    return value if isinstance(value, dict) else {}


class WhatsApp:
    def __init__(self, store, client, *, phone_id, version, token, secret, verify_token):
        if (not re.fullmatch(r"[0-9]+", phone_id) or not re.fullmatch(r"v[0-9]+\.[0-9]+", version)
                or not all((secret, token, verify_token, store.business))):
            raise ValueError("Invalid WhatsApp configuration")
        self.store, self.client, self.phone_id = store, client, phone_id
        self._url = f"https://graph.facebook.com/{version}/{phone_id}/messages"
        self._secret, self._verify, self._token = secret.encode(), verify_token.encode(), token
        with closing(sqlite3.connect(store.path)) as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS receipts (tag TEXT PRIMARY KEY, until INTEGER);
              CREATE INDEX IF NOT EXISTS receipt_expiry ON receipts(until);
            """)

    def receive(self, body, signature):
        expected = "sha256=" + hmac.digest(self._secret, body, "sha256").hex()
        if not signature or not hmac.compare_digest(expected.encode(), signature.encode()):
            return 403
        try:
            event = mapping(json.loads(body))
        except (ValueError, RecursionError):
            return 400
        if event.get("object") != "whatsapp_business_account":
            return 200
        for entry in objects(event.get("entry")):
            for change in objects(entry.get("changes")):
                value = mapping(change.get("value"))
                meta = mapping(value.get("metadata"))
                if change.get("field") != "messages" or meta.get("phone_number_id") != self.phone_id:
                    continue
                for message in objects(value.get("messages")):
                    self._handle(message)
        return 200

    def _handle(self, message):
        mid, sender = message.get("id"), message.get("from")
        if not isinstance(mid, str) or not mid or len(mid) > 512:
            return
        if not isinstance(sender, str) or not re.fullmatch(r"[0-9]{6,15}", sender):
            return
        try:
            number = normalize(sender)
            sent = int(message.get("timestamp"))
        except (ValueError, TypeError, OverflowError):
            return
        kind = message.get("type")
        if kind == "text":
            text = mapping(message.get("text")).get("body")
            parsed = re.fullmatch(r"VERIFY ([0-9]{6})", str(text))
        elif kind == "interactive":
            interactive = mapping(message.get("interactive"))
            if interactive.get("type") != "button_reply":
                return
            button = mapping(interactive.get("button_reply")).get("id")
            parsed = re.fullmatch(r"(yes|no):([0-9a-f]{32})", str(button))
        else:
            return
        if not parsed:
            return
        store = self.store
        actor = store.digest("whatsapp", number)
        with store.transaction() as (db, now):
            if not now - WINDOW < sent <= now + 30:
                return
            db.execute("DELETE FROM receipts WHERE until<=?", (now,))
            if not db.execute("INSERT OR IGNORE INTO receipts VALUES (?,?)",
                              (store.digest("message", mid), sent + WINDOW)).rowcount:
                return
            if not ratelimit.sender(db, now, actor):
                return
            if kind == "interactive":
                store._respond(db, actor, *parsed.groups())
                return
            prompt = store._match(db, now, actor, number, code=store.digest("code", parsed[1]),
                                  sent=sent)
        if prompt:
            self._send(sender, prompt, sent)

    def _send(self, sender, prompt, sent):
        buttons = [{"type": "reply", "reply": {"id": f"{action}:{prompt.challenge}", "title": title}}
                   for action, title in (("yes", "Confirm"), ("no", "Not me"))]
        payload = {"messaging_product": "whatsapp", "to": sender, "type": "interactive",
                   "interactive": {"type": "button", "body": {"text": prompt.text},
                                   "action": {"buttons": buttons}}}
        if self.store.clock() < sent + WINDOW:
            try:
                response = self.client.post(self._url, json=payload, timeout=8,
                                            headers={"Authorization": f"Bearer {self._token}"})
                response.raise_for_status()
                return
            except httpx.HTTPError:
                logging.getLogger(__name__).warning("WhatsApp confirmation delivery failed")
        self.store.delivery_failed(prompt)

    def webhook(self, environ, start_response):
        """WSGI endpoint. Do not record the GET query string in access logs."""
        def finish(code, body=b""):
            reasons = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
                       405: "Method Not Allowed", 413: "Payload Too Large"}
            start_response(f"{code} {reasons[code]}", [("Content-Type", "text/plain"),
                                                       ("Cache-Control", "no-store")])
            return [body]

        if environ["PATH_INFO"] != "/webhook":
            return finish(404)
        if environ["REQUEST_METHOD"] == "GET":
            params = parse_qs(environ.get("QUERY_STRING", ""))
            token = params.get("hub.verify_token", [""])[0].encode()
            challenge = params.get("hub.challenge", [""])[0]
            if (params.get("hub.mode") == ["subscribe"] and challenge
                    and hmac.compare_digest(token, self._verify)):
                return finish(200, challenge.encode())
            return finish(403)
        if environ["REQUEST_METHOD"] != "POST":
            return finish(405)
        try:
            length = int(environ.get("CONTENT_LENGTH", ""))
        except (ValueError, TypeError):
            return finish(400)
        if not 0 < length <= MAX_BODY:
            return finish(413)
        body = environ["wsgi.input"].read(length)
        return finish(self.receive(body, environ.get("HTTP_X_HUB_SIGNATURE_256")))
