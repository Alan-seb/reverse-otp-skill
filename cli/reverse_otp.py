"""Local development only. Production codes belong in the user's app."""
import argparse
from dataclasses import asdict
import json
import os
import sqlite3
import sys

from server.app import serve, service
from server.ratelimit import RateLimited


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="reverse-otp")
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="create and display a development ticket")
    start.add_argument("--number", required=True)
    start.add_argument("--app", required=True)
    commands.add_parser("status").add_argument("session_id")
    commands.add_parser("serve", help="run configured bot adapters")
    args = parser.parse_args()
    try:
        store = service()
        if args.command == "start":
            print(json.dumps(asdict(store.start(args.number, args.app, "127.0.0.1", "localhost"))))
        elif args.command == "status":
            state = store.status(args.session_id)
            print(state or "UNKNOWN")
            return 0 if state else 1
        else:
            serve(store)
    except (ValueError, RateLimited) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (sqlite3.Error, OSError):
        print("Check the database path, permissions and listener availability.", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
