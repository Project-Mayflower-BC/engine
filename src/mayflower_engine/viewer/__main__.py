"""Game viewer on localhost: scrub through recorded and simulated games.

    uv run python -m mayflower_engine.viewer                     recordings from ~/Downloads
    uv run python -m mayflower_engine.viewer --recordings DIR --port 8765 --no-browser
"""

from __future__ import annotations

import argparse
from pathlib import Path

from .server import serve


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--recordings", default=str(Path.home() / "Downloads"), help="folder with Collector exports")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    serve(Path(args.recordings).expanduser(), args.port, not args.no_browser)


if __name__ == "__main__":
    main()
