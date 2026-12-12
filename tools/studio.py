"""Open the Step 17 Web Studio in the system browser.

Examples:
    .\\.venv\\Scripts\\python.exe tools\\studio.py
    .\\.venv\\Scripts\\python.exe tools\\studio.py --no-browser --port 8765

The server binds to 127.0.0.1 only and serves the project tree plus the
validated-upload / pose-library API.  It is the same server the tray's
"Open Studio" action starts.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.studio_server import StudioServer  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the local VRM Web Studio")
    parser.add_argument("--port", type=int, default=0, help="0 picks a free port")
    parser.add_argument(
        "--no-browser", action="store_true", help="do not open the system browser"
    )
    parser.add_argument(
        "--root", default=str(ROOT), help="project root to serve (default: repo)"
    )
    args = parser.parse_args(argv)
    server = StudioServer(args.root, port=args.port).start()
    print(f"Studio: {server.url}")
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        import webbrowser

        webbrowser.open(server.url)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
