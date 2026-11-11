from __future__ import annotations

from typing import Any, Sequence

from .base import Bot


class RandomBot(Bot):
    """Uniformly random legal move. The baseline every other bot must beat."""

    name = "random"

    def choose_move(self, view: Any, legal_moves: Sequence[Any], time_limit: float | None) -> Any:
        return self.rng.choice(legal_moves)
