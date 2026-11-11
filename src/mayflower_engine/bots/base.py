"""Common bot interface (FR-06).

A bot only ever sees a view and the list of legal moves for its seat.
It never receives the full state.
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from typing import Any, Sequence

from ..settings import GameSettings


class Bot(ABC):
    name: str = "bot"

    def __init__(self) -> None:
        self.seat: int = -1
        self.settings: GameSettings | None = None
        self.rng = random.Random(0)

    def reset(self, seat: int, settings: GameSettings, seed: int) -> None:
        """Called once before each game."""
        self.seat = seat
        self.settings = settings
        self.rng = random.Random(f"{self.name}:{seed}:{seat}")

    @abstractmethod
    def choose_move(self, view: Any, legal_moves: Sequence[Any], time_limit: float | None) -> Any:
        """Return one element of `legal_moves` within `time_limit` seconds."""

    def win_probability(self, view: Any) -> float | None:
        """Estimated chance this seat wins from `view`, or None if the bot has no estimate."""
        return None
