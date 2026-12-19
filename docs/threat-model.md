# Threat model and test map

The trusted app, bot runner, SQLite file, server clock and environment are inside the trust boundary. A compromised worker or database writer can subvert the result. Treat tickets, links, callbacks and sender claims as untrusted outside the matching platform adapter.

| Threat | Enforced behavior | Tests under tests/ |
| --- | --- | --- |
| Someone else's Telegram contact | Private chat, same chat and sender, explicit contact user ID equality | test_contact_spoof.py · test_other_or_missing_contact_id, test_no_groups_or_unknown_formats |
| Number mismatch | Normalize the sender and require the expected E.164 digest on both paths | test_contact_spoof.py · test_wrong_number_link_and_code, test_poll_to_verified and test_webhook_sig.py · test_sender_and_destination |
| Relay phishing | Show masked number, app, elapsed time and request region. Require the same actor and a fresh button challenge. Log and lock on Not me. | test_relay_confirm.py · both tests |
| Forged or repeated webhooks | Verify the original bytes first, restrict the business phone ID, record each message once in the same transaction as matching | test_webhook_sig.py · test_signature_before_parsing, test_signed_button_and_replays, test_duplicate_wrong_code_charged_once |
| Guessing | Six digits from secrets.randbelow, constant-time digest comparisons, five-minute lifetime, lock at five misses | test_state_machine.py · test_ticket_and_no_plaintext, test_expired_code_link_and_pending and test_ratelimit.py · test_five_wrong_codes, test_wrong_number_deep_link_cap |
| Spam and cost | Ignore unrecognized formats and apply persistent rolling limits | test_ratelimit.py · test_sender_and_silent_drop, test_phone_across_ips_concurrent, test_ip_across_numbers and test_contact_spoof.py · test_no_groups_or_unknown_formats |
| Replay or racing actions | Consume the code when entering confirmation, bind channel and actor, serialize writes and keep terminal states final | test_state_machine.py · test_reuse_and_collision, test_concurrent_confirm_or_deny, test_expired_callback, test_terminal_states_and_skipped_steps |
| Log exposure | Suppress token-bearing request logs, redact transport failures and omit query logs | test_webhook_sig.py · test_logs_exclude_secrets, test_delivery_failure |

## Limits and tradeoffs

Creation allows three sessions per normalized number and 30 per originating IP per rolling hour. Recognized bot interactions are limited to 20 per sender per minute. Matching is limited to ten per normalized sender number per minute across both channels. Invalid manual guesses have no session identifier, so each miss counts against all outstanding sender requests for the authenticated number. A wrong number with a deep link counts against the named session. A leaked link can therefore be used to lock a request.

The service uses one SQLite transaction per decision. CREATED advances to AWAITING_SENDER in the creation transaction. A matched sender moves to AWAITING_CONFIRM. Only a fresh positive button from the bound sender reaches VERIFIED. Expiry, denial, excessive misses or failed confirmation delivery end the request in EXPIRED, LOCKED or FAILED. An interrupted process can leave a pending request until expiry. A lost reply never grants access. Relay warnings reduce risk only if users read them.

A six-digit value may recur in a future session after its one-hour reservation. The old session cannot be reused. The app must bind and consume its own success once. A visible session ID or a historical VERIFIED result alone must never sign someone in.
