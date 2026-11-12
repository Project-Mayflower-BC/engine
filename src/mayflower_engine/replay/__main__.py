"""Replay Collector recordings through the rules and print what disagrees.

    uv run python -m mayflower_engine.replay ~/Downloads/colonist-*.json [--all-issues]
"""

from __future__ import annotations

import argparse
import sys

from .colonist import LoadError, load
from .replayer import replay


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--all-issues", action="store_true", help="print every issue, not just the first 15 per game")
    args = ap.parse_args(argv)
    bad = 0
    for path in args.files:
        try:
            record = load(path)
        except LoadError as e:
            print(f"{path}\n  skipped: {e}\n")
            continue
        result = replay(record)
        print(result.summary())
        issues = result.issues if args.all_issues else result.issues[:15]
        for issue in issues:
            print("   ", issue)
        if len(result.issues) > len(issues):
            print(f"    ... {len(result.issues) - len(issues)} more (--all-issues)")
        print()
        bad += bool(result.errors or result.mismatches)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
