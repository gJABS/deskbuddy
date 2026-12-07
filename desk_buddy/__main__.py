from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import webbrowser
from urllib.parse import quote

from . import config
from .assets import AssetError, ensure_assets
from .hub import Hub
from .server import create_app


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Desk Buddy: posture and phone-use reminders using Laya.")
    # hosts such as Azure App Service set PORT and need 0.0.0.0
    ap.add_argument("--bind", default=os.environ.get("DESK_BUDDY_BIND", "127.0.0.1"),
                    help="address to listen on (default: $DESK_BUDDY_BIND or 127.0.0.1)")
    ap.add_argument("--port", type=int, default=os.environ.get("PORT", "8765"),
                    help="port to listen on (default: $PORT or 8765)")
    ap.add_argument("--max-users", type=int, default=os.environ.get("DESK_BUDDY_MAX_USERS", "20"),
                    help="how many browsers can use it at once (default: $DESK_BUDDY_MAX_USERS or 20)")
    ap.add_argument("--no-browser", action="store_true", help="don't open the UI in a browser")
    return ap.parse_args(argv)


def main() -> None:
    args = parse_args()
    try:
        research_key = config.research_key()
    except ValueError as e:
        sys.exit(str(e))

    try:
        ensure_assets()
    except (AssetError, OSError) as e:
        sys.exit(f"Couldn't set up the MediaPipe files for the browser: {e}")

    hub = Hub(max_users=args.max_users)
    print(hub.laya.check()["message"])

    url = f"http://{'127.0.0.1' if args.bind == '0.0.0.0' else args.bind}:{args.port}"
    print(f"Desk Buddy is running at {url} (Ctrl+C to quit)")
    if args.bind not in ("127.0.0.1", "localhost"):
        print(f"It's listening on {args.bind}, so anyone who can reach this machine can use it. "
              "Each browser gets its own private session.")
    print("Your browser will ask for camera access the first time.")
    if research_key is None:
        print("Research tools are off. Set DESK_BUDDY_RESEARCH_KEY to turn them on.")
    else:
        # one URL for the study team, key included
        print(f"Research page (logs in by itself): {url}/research?key={quote(research_key, safe='')}")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, (url,)).start()

    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    try:
        create_app(hub, research_key).run(host=args.bind, port=args.port, threaded=True)
    finally:
        hub.stop()


if __name__ == "__main__":
    main()
