# reverse-otp

A Python 3.11 reference service and builder skill for Codex and Claude Code. Your app displays a link and a six-digit fallback. The user opens Telegram or sends the prefilled WhatsApp message, then confirms the request inside the chat. The service sends no SMS.

**A successful check establishes control of a messaging account associated with the expected number. It does not prove current SIM possession.** See [limitations and recovery](docs/limitations.md), [threats and tests](docs/threat-model.md) and [privacy](docs/privacy.md).

## Telegram terminal demo

These images use CLI output from an offline run with a simulated Telegram conversation. The session, number and code are sample values.

1. **Create a request.** The CLI returns a Telegram link, a six-digit fallback and a five-minute expiry.

   ![Terminal showing a new session ID, fallback code, expiry and Telegram link](docs/demo/01-start.png)

2. **Share your number in Telegram.** After the number matches, the status reads `AWAITING_CONFIRM`. Review the app name and request details in the bot chat.

   ![Terminal status awaiting confirmation alongside the Telegram bot's masked-number prompt](docs/demo/02-confirm.png)

3. **Tap Confirm.** Running `reverse-otp status` again returns `VERIFIED`.

   ![Terminal showing VERIFIED after the user confirms in Telegram](docs/demo/03-verified.png)

## Install the skill

Choose **the full repository** to reuse the Python implementation and its offline test suite. Choose **SKILL.md alone** to have your agent build the implementation from the instructions. The single file includes the specification and license. It contains no executable service.

From the root of the project where you want to use the skill, copy this repository’s HTTPS clone URL from GitHub. Run the commands for your agent in a shell with Git installed. Use an empty destination.

**[Codex](https://learn.chatgpt.com/docs/build-skills)**

```sh
mkdir -p .agents/skills
git clone --depth 1 YOUR_REPOSITORY_URL .agents/skills/reverse-otp
```

**[Claude Code](https://code.claude.com/docs/en/skills)**

```sh
mkdir -p .claude/skills
git clone --depth 1 YOUR_REPOSITORY_URL .claude/skills/reverse-otp
```

Replace `YOUR_REPOSITORY_URL` with the copied URL. For a project you plan to commit, copy the extracted repository files into the same destination without a nested `.git` directory. For the single-file option, save [SKILL.md](SKILL.md) directly inside the destination folder instead. Start a new agent session in your project.

| Agent | Try this prompt |
| --- | --- |
| Codex | `$reverse-otp Add Telegram phone verification to my app. Run the offline tests.` |
| Claude Code | `/reverse-otp Add phone verification without SMS using Telegram.` |

The agent scaffolds the service in your project. Configure your own credentials privately when you are ready for live testing. Installing the Python package alone provides the CLI and service, separate from agent discovery.

## Telegram on a laptop

From this folder, set up an isolated environment and run the offline suite. It uses real SQLite files, simulated Telegram long polling and signed WhatsApp requests through WSGI. No platform credentials are required for tests.

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
```

For a live development check, create a dedicated test bot with [BotFather](https://core.telegram.org/bots/tutorial#obtain-your-bot-token). Use a bot without a configured Telegram webhook and run one polling worker. The [Bot API](https://core.telegram.org/bots/api#getupdates) needs outbound HTTPS only. Contact sharing uses a [private chat keyboard](https://core.telegram.org/bots/api#keyboardbutton).

In **zsh** on macOS, set the username without the @ sign. The following creates a temporary local key and reads the bot token without echoing it. Keep this shell open. Use a persistent secret manager for a real deployment.

```zsh
export TELEGRAM_BOT_USERNAME='replace_with_your_bot_username'
export REVERSE_OTP_DB="$PWD/reverse-otp.sqlite3"
export REVERSE_OTP_HMAC_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
read -rs 'TELEGRAM_BOT_TOKEN?Test bot token (hidden) '
export TELEGRAM_BOT_TOKEN
reverse-otp serve &
worker=$!
```

Run these commands yourself in the same shell. The example is synthetic. For a real check, replace the number with the international number of your own test account. CLI arguments can appear in history and process listings. Keep development tickets out of chat and logs.

```sh
reverse-otp start --number +14155552671 --app "AppX"
```

1. Open the returned Telegram link and tap **Start**, or send `VERIFY` followed by a space and the six displayed digits. Keep leading zeros.
2. Tap **Share my number** in the private chat. Check the masked number, app, time and origin before tapping **Confirm**. The CLI reports the origin as localhost. **Not me** locks the request.
3. Replace SESSION_ID below with the returned session ID. Stop the worker after testing.

```sh
reverse-otp status SESSION_ID
kill "$worker"
unset TELEGRAM_BOT_TOKEN REVERSE_OTP_HMAC_KEY
```

A new temporary key makes older pending sessions unusable. For repeated testing across shells, inject the same key and database path into each process. If the bot is silent, check the bot username, token, active polling workers, expiry and limits. Unrecognized messages and mismatches receive no detailed error.

## Integrate with a Python backend

Install the package in the backend's environment. The trusted application and worker share a local SQLite file. This example uses the Python API for creation and status. No public creation or status server is included.

```python
from server.app import service

verification = service()

def request_verification(app_session, expected_e164, client_ip, trusted_region):
    ticket = verification.start(expected_e164, "AppX", client_ip, region=trusted_region)
    app_session["pending_phone"] = ticket.session_id  # server-side session
    return {"telegram": ticket.telegram, "whatsapp": ticket.whatsapp,
            "code": ticket.code, "expires_at": ticket.expires_at}

def check_verification(app_session):
    return verification.status(app_session["pending_phone"])
```

Use a backend-controlled app name, a trusted request IP and a coarse region from your existing infrastructure. Omit the region argument when unknown. The service never guesses location from the phone prefix. Catch `server.ratelimit.RateLimited` and invalid input (`ValueError`) at your app boundary. Return tickets only to the initiating client with caching disabled.

Bind the ticket to the account, action and expected number in your own server-side state. Invalidate the binding on edits or cancellation. Poll only the stored ID. On VERIFIED, atomically consume that binding once in the same transaction as the intended action. Never accept an arbitrary session ID supplied by the browser. AWAITING_SENDER and AWAITING_CONFIRM are pending. FAILED, LOCKED and EXPIRED require a fresh request. Unknown IDs return None.

## WhatsApp Cloud API

Use a dedicated business number separate from personal WhatsApp. Configure the [official Cloud API](https://www.postman.com/meta/whatsapp-business-platform/request/ne00kt6/send-reply-button). The worker enables each adapter whose public username or number is configured. Both can run together.

| Environment variable | Value |
| --- | --- |
| REVERSE_OTP_DB | Shared SQLite path, defaults to reverse-otp.sqlite3 in the working directory |
| REVERSE_OTP_HMAC_KEY | Persistent high-entropy ASCII secret, generate from at least 32 random bytes |
| TELEGRAM_BOT_USERNAME | Telegram username without @, enables Telegram |
| TELEGRAM_BOT_TOKEN | BotFather token for the polling worker |
| WHATSAPP_NUMBER | Dedicated business number in E.164, enables WhatsApp |
| WHATSAPP_PHONE_ID | Meta phone number ID for the business number |
| WHATSAPP_API_VERSION | Supported Graph API version for your Meta app, including the v prefix |
| WHATSAPP_ACCESS_TOKEN | Cloud API access token for sending replies |
| WHATSAPP_APP_SECRET | Meta app secret for POST signature checks |
| WHATSAPP_VERIFY_TOKEN | Separate random subscription token configured in the Meta dashboard |

1. Inject the settings through the worker environment. The application needs only the shared database path, HMAC key and configured public channel identifiers.
2. Start `reverse-otp serve`. For WhatsApp it listens on `127.0.0.1:8080/webhook`. Expose that path through an HTTPS reverse proxy with access logging disabled, request timeouts and a 1 MiB body limit. Preserve the original body, content length and signature header. The bundled single-threaded WSGI listener is for development. Use a production WSGI host for deployment.
3. Register the HTTPS callback and verification token with Meta and subscribe to messages. The GET challenge is separate from [Meta's POST signature check](https://github.com/fbsamples/whatsapp-api-examples/blob/main/signature-validation-with-webhooks-payloads/app.py). Verification requires an actual sender phone number. Username-only identifiers are ignored.
4. Open the returned WhatsApp link, send the prefilled text and choose **Confirm** or **Not me**. The bot only replies to a matching inbound message within the 24-hour window. A session itself lasts five minutes. No unofficial clients are used.

[MIT license](LICENSE)
