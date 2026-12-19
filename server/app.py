"""Trusted, in-process application API and local adapter runner."""
import os
from threading import Thread
from wsgiref.simple_server import make_server, WSGIRequestHandler

import httpx

from .sessions import Sessions
from .telegram_adapter import Telegram
from .whatsapp_adapter import WhatsApp


def required(name):
    value = os.getenv(name)
    if not value or not value.isascii() or not value.isprintable() or value != value.strip():
        raise ValueError(f"Set {name} in the service environment")
    return value


def service():
    bot = os.getenv("TELEGRAM_BOT_USERNAME")
    business = os.getenv("WHATSAPP_NUMBER")
    if not bot and not business:
        raise ValueError("Set TELEGRAM_BOT_USERNAME or WHATSAPP_NUMBER")
    return Sessions(os.getenv("REVERSE_OTP_DB", "reverse-otp.sqlite3"),
                    required("REVERSE_OTP_HMAC_KEY").encode(), bot=bot, business=business)


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        # Meta's verification token travels in the query string.
        pass


def serve(store):
    with httpx.Client(trust_env=False, follow_redirects=False) as client:
        telegram = Telegram(store, required("TELEGRAM_BOT_TOKEN"), client) if store.bot else None
        if store.business:
            whatsapp = WhatsApp(store, client, phone_id=required("WHATSAPP_PHONE_ID"),
                                version=required("WHATSAPP_API_VERSION"),
                                token=required("WHATSAPP_ACCESS_TOKEN"),
                                secret=required("WHATSAPP_APP_SECRET"),
                                verify_token=required("WHATSAPP_VERIFY_TOKEN"))
            with make_server("127.0.0.1", 8080, whatsapp.webhook, handler_class=QuietHandler) as server:
                if telegram:
                    Thread(target=telegram.run, daemon=True).start()
                server.serve_forever()
        elif telegram:
            telegram.run()
