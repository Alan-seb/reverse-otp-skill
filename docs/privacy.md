# Data handling

The service normalizes the expected number in memory with phonenumbers. SQLite receives an HMAC-SHA-256 of that E.164 value from the start, including after verification. No raw phone number is written to the service database. The same applies to incoming contacts and WhatsApp sender numbers. The bot shows a masked number in the confirmation message. Never put personal data into the app or region labels.

| Data | Storage and lifetime |
| --- | --- |
| Number and originating IP | Domain-separated keyed hashes on the session. Treat hashes as linkable personal data. |
| Session | Random identifier, trusted app and region, timestamps, attempts and status remain until the operator removes the record. |
| Sender and challenge | Hashed actor and random button nonce while awaiting confirmation. Cleared on termination. |
| Manual code | Keyed digest until matched or terminated. Pending Telegram inputs expire within five minutes. A second keyed digest reserves the number/code pair for an hour. |
| Abuse controls | Hashed identifiers and timestamps for sliding limits up to an hour. WhatsApp message IDs are hashed and deduplicated through the 24-hour reply window. |

Expiry is checked on access. Cleanup of temporary rows is lazy, so idle databases may retain expired digests. No request can use them after expiry. This implementation has no background retention job. Set a deletion schedule for session history and backups appropriate to your application. Retain the rate-limit and deduplication records for their full windows.

Run under a dedicated account in a private directory. Keep the HMAC key separate from the database. All app and worker processes must share the same database and key. Rotating the key invalidates active matches and disrupts abuse counters. Plan rotation between verification windows.

The host app, terminal history, process arguments, messaging platforms, notifications and reverse proxies have separate retention policies. Use synthetic data with the CLI. Keep raw numbers out of logs and delete any temporary verification copies within 24 hours. Disable query, header and body logging on the webhook path, including at the proxy. Exclude links and codes from analytics, crash reports and chat. The service logs a denial without the sender or ticket details.
