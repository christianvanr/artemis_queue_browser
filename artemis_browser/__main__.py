"""Start: python -m artemis_browser [--profile NAME]

On start-up you pick a profile (e.g. production, test). Profiles are managed in the TUI
itself and stored encrypted in config.dat in the program folder.

Ad hoc (without a profile): --url ... [--user ... --password ...]
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from .app import ArtemisBrowserApp


def main() -> int:
    p = argparse.ArgumentParser(
        prog="artemis_browser",
        description="Browse messages in Apache Artemis queues without consuming them.",
    )
    p.add_argument("--profile", help="Connect directly to this profile")
    p.add_argument("--url", help="Connect ad hoc without a profile (env ARTEMIS_URL)")
    p.add_argument("--user", help="Username for --url (env ARTEMIS_USER)")
    p.add_argument("--password", help="Password for --url (env ARTEMIS_PASSWORD)")
    p.add_argument("--broker", help="Broker name for --url (default: auto-detect)")
    p.add_argument("--insecure", action="store_true", help="Skip TLS verification for --url")
    p.add_argument("--page-size", type=int, default=50, help="Messages per page (default 50)")
    args = p.parse_args()

    adhoc = None
    url = args.url or os.getenv("ARTEMIS_URL")
    if url:
        user = args.user or os.getenv("ARTEMIS_USER")
        password = args.password or os.getenv("ARTEMIS_PASSWORD")
        if user and not password:
            try:
                password = getpass.getpass(f"Password for {user}: ")
            except (KeyboardInterrupt, EOFError):
                return 1
        adhoc = {"url": url, "user": user, "password": password,
                 "broker": args.broker or os.getenv("ARTEMIS_BROKER"),
                 "insecure": args.insecure}

    app = ArtemisBrowserApp(page_size=max(1, args.page_size), profile=args.profile,
                            adhoc=adhoc)
    app.run()
    # Textual sets return_code 1 after a crash; pass it on so start.cmd/start.sh pause
    # and the traceback stays readable.
    return app.return_code or 0


if __name__ == "__main__":
    sys.exit(main())
