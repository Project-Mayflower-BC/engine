"""Throughput benchmark (NFR-04): random games per second on one core.

    uv run python -m mayflower_engine.bench --game toy --games 1000 --seed 0
"""

from __future__ import annotations

import argparse
import time

from .bots import RandomBot
from .games import get_game
from .runner import play_game
from .settings import GameSettings


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game", default="toy")
    ap.add_argument("--games", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--players", type=int, default=4)
    ap.add_argument("--vp", type=int, default=10)
    args = ap.parse_args(argv)

    game = get_game(args.game)
    settings = GameSettings(num_players=args.players, vp_to_win=args.vp)
    bots = [RandomBot() for _ in range(args.players)]

    wins = [0] * args.players
    moves = 0
    start = time.perf_counter()
    for i in range(args.games):
        r = play_game(game, bots, settings, args.seed + i, record_moves=False)
        moves += r.num_moves
        if r.winner is not None:
            wins[r.winner] += 1
    elapsed = time.perf_counter() - start

    print(f"game={args.game} players={args.players} vp={args.vp} games={args.games} seed={args.seed}")
    print(f"{args.games / elapsed:,.1f} games/s   {moves / elapsed:,.0f} moves/s   {moves / args.games:.1f} moves/game")
    print("wins by seat:", wins)


if __name__ == "__main__":
    main()
