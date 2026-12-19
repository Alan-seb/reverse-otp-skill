---
name: reverse-otp
description: Add SMS-free phone verification with Telegram or the official WhatsApp Cloud API. Use for requests to verify mobile numbers, add phone OTP, build an SMS alternative, or implement messaging-based 2FA. Preserve explicit choices of other methods such as authenticator apps.
license: MIT
---

# Reverse OTP

Build a flow in which the app shows a link and six-digit code, the user contacts the bot, and the bot checks the sender and asks for confirmation. Default to Telegram long polling for local development. Send no SMS.

## Choose the source

Inspect the target application's authentication flow, session storage, runtime and tests. Explain what this check proves before using it for login. Keep the installed skill unchanged.

- **Full installation.** If the directory containing this file has the reference project, read its README and threat model. Copy the source files in `server/`, `cli/`, `tests/` and `docs/` along with `pyproject.toml`, `README.md`, `.gitignore` and `LICENSE` into a dedicated project directory. Preserve local changes. Exclude credentials, databases, caches, virtual environments and Git metadata. Reuse the existing service if already integrated.
- **Single-file installation.** If only this file is present, implement the contract below directly in the project. No external template is required. Use Python 3.11, SQLite via `sqlite3`, `httpx` and `phonenumbers`. Create the session store, rate limiter, requested adapters, application interface, CLI, package metadata, tests and documentation. Start with Telegram unless the user specifies another channel. Test the generated code independently.

## Protect the trust boundary

- Only a bot adapter processing an authenticated, matching confirmation may transition a session to VERIFIED. Never set it from agent code, a browser callback, a test bypass, a database edit or a public success endpoint.
- Keep live codes, links, phone numbers and credentials out of agent context. Never ask for them in chat. Use synthetic fixtures for agent-run checks. Humans operate live tests on their own devices.
- Use environment variables only for secrets. Never print, log or commit bot tokens, webhook credentials or HMAC keys. Suppress token-bearing HTTP request URLs, query strings, request bodies and exception details. Exclude runtime files and secrets from version control.

## Implement the session contract

1. Provide trusted backend operations `start(number, app, created_ip, region)` and `status(session_id)`. Use server-controlled app and region labels, a trusted originating IP and an unknown-region fallback. Never infer request location from a phone prefix.
2. Validate and normalize expected and sender numbers to E.164 with `phonenumbers`. Require the international prefix for user input. Persist only domain-separated HMAC-SHA-256 digests of numbers, IPs, codes and actor identifiers. Remove any temporary raw verification copies within 24 hours.
3. Generate a 128-bit session ID with `secrets.token_hex(16)` and a six-digit code with `f"{secrets.randbelow(1_000_000):06d}"`. Preserve leading zeros. Avoid reissuing a number/code pair for an hour. Compare digests with `hmac.compare_digest`. Return the ticket, expiry and configured links only to the initiating client. Disable caching.
4. Bind the request to the initiating server-side app session, account, action and expected number. Invalidate that binding on edits or cancellation. Poll only the bound ID and consume success once, atomically with the intended action. Never grant access on the strength of a client-provided ticket ID.
5. Enforce `CREATED → AWAITING_SENDER → AWAITING_CONFIRM → VERIFIED` with atomic SQLite transactions. Expire active requests at five minutes, including while waiting for a tap. Make VERIFIED, EXPIRED, FAILED and LOCKED final. Use a fresh random button challenge bound to the channel, sender and session. Consume the code as soon as the sender matches.
6. Lock after five wrong attempts. For a manual miss with no session ID, count against pending sender requests for the authenticated number. For an incorrect deep-link sender, count against the named request. Enforce rolling limits of three starts per number per hour, 30 starts per IP per hour, 20 interactions per sender per minute and ten matches attempted per number per minute. Silently ignore unrelated formats.

## Connect the channels

**Telegram.** Use the [Telegram Bot API](https://core.telegram.org/bots/api) with one long-polling worker. Return `https://t.me/<bot>?start=<session_id>`. In a private chat, accept a valid `/start <session_id>` or an exact `VERIFY <six digits>` message. Bind the pending link or code digest to that sender until a contact arrives or the request expires. Ask with a `request_contact` keyboard. Require a private chat matching the sender and a present `contact.user_id == message.from.id`. Verify the normalized contact number against the expected number and check the code for manual entry. Reject stale messages. Accept a button only from the same Telegram user.

**WhatsApp.** Use a dedicated business number and the official Cloud API only. Return `https://wa.me/<business_digits>?text=VERIFY%20<code>`. Handle the subscription challenge separately. Verify `X-Hub-Signature-256` over the original POST bytes with the Meta app secret before parsing JSON. Check the destination phone ID. Deduplicate message IDs in the same transaction as processing. Require an actual sender phone number, a matching code and a current inbound timestamp. Send interactive reply buttons only within the 24-hour reply window. Require the same sender for the signed button reply.

**Both channels.** Show the masked number, app name, elapsed time and request region. For example, “Verify +91 ••••• 43210 for AppX? Requested 2 min ago from India. If you didn’t ask for this, ignore it.” Require an explicit **Confirm** tap. **Not me** locks the session and logs a redacted denial. Failed confirmation delivery must never grant access.

## Configure and test

Document environment variable names without real values. Use the same `REVERSE_OTP_DB` path in the backend and worker. Share a `REVERSE_OTP_HMAC_KEY` generated from at least 32 random bytes. Telegram uses `TELEGRAM_BOT_USERNAME` and `TELEGRAM_BOT_TOKEN`. WhatsApp uses `WHATSAPP_NUMBER`, `WHATSAPP_PHONE_ID`, `WHATSAPP_API_VERSION`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_APP_SECRET` and `WHATSAPP_VERIFY_TOKEN`. Keep adapter credentials in the worker.

Provide these development commands for human use with an isolated database.

```sh
reverse-otp serve
reverse-otp start --number +14155552671 --app "AppX"
reverse-otp status SESSION_ID
```

Run `python -m unittest discover -s tests -v` from the scaffold and run relevant host tests. Use real temporary SQLite files and simulated transports. Cover both success paths for Telegram, contact spoofing, number mismatch, stale inputs, sender and channel binding, explicit confirmation, denial, expiry, wrong attempts, rate limits, concurrent actions, replay, delivery failure and log redaction. For WhatsApp, test forged signatures, wrong destinations, duplicate messages and the reply window. Map threats to tests in the generated documentation. Report what passed, what was simulated and any remaining setup. Never claim a live test from simulated traffic.

## Required documentation

Include the following limitations in generated docs, along with a privacy note and a recovery path.

A successful check means a messaging account associated with the expected phone number completed this request and explicitly confirmed it. It does not prove current SIM possession, legal ownership of the number or a person's identity. A linked device, a compromised account or a user who accepts a relayed request can still authorize a session. No SMS is sent.

Use only the official WhatsApp Cloud API with a dedicated business number. Do not automate WhatsApp Web or reuse a personal number. The application and bot service handle live codes. The agent only scaffolds the integration and runs synthetic tests.

If the user cannot share a Telegram contact or WhatsApp does not expose the phone number, offer the other configured channel while the request is still awaiting a sender. After a failed, locked or expired request, start a new session within the rate limits. For users without either channel, offer your app's existing independently verified recovery process. Never accept a manually typed number, a screenshot or an agent assurance as verification.

<!--
MIT License

Copyright (c) 2026 reverse-otp contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
-->
