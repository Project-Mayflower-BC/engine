"""Flat Monte Carlo benchmark bot.

For each legal move: sample a full state consistent with the view, play the
move, finish the game with random play, and score the result for our seat.
Picks the move with the best average. Simple, game-agnostic, and much
stronger than random, so it is the first bar for real bots to clear.
"""

from __future__ import annotations

import time
from typing import Any, Sequence

from ..game import Game
from .base import Bot


class FlatMonteCarloBot(Bot):
    name = "flat_mc"

    def __init__(self, game: Game, rollouts_per_move: int = 20, max_rollout_moves: int = 2000) -> None:
        super().__init__()
        self.game = game
        self.rollouts_per_move = rollouts_per_move
        self.max_rollout_moves = max_rollout_moves
        self._last_estimate: float | None = None

    def choose_move(self, view: Any, legal_moves: Sequence[Any], time_limit: float | None) -> Any:
        if len(legal_moves) == 1:
            return legal_moves[0]
        deadline = None if time_limit is None else time.perf_counter() + 0.9 * time_limit
        totals = [0.0] * len(legal_moves)
        counts = [0] * len(legal_moves)

        # Round-robin over moves so a deadline cut still leaves a fair comparison.
        for _ in range(self.rollouts_per_move):
            for i, move in enumerate(legal_moves):
                if deadline is not None and time.perf_counter() > deadline:
                    break
                state = self.game.determinize(view, self.rng)
                state = self.game.apply(state, move)
                totals[i] += self._rollout(state)
                counts[i] += 1
            else:
                continue
            break

        averages = [t / c if c else float("-inf") for t, c in zip(totals, counts)]
        best = max(range(len(legal_moves)), key=averages.__getitem__)
        self._last_estimate = averages[best] if counts[best] else None
        return legal_moves[best]

    def win_probability(self, view: Any) -> float | None:
        return self._last_estimate

    def _rollout(self, state: Any) -> float:
        game = self.game
        for _ in range(self.max_rollout_moves):
            if game.is_terminal(state):
                return game.returns(state)[self.seat]
            state = game.apply(state, self.rng.choice(game.legal_moves(state)))
        return 0.0
