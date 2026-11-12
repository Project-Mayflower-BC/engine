"""Registry of rules modules, so tools can pick a game by name.

"""

from __future__ import annotations

from typing import Callable

from ..game import Game
from .catan import CatanGame
from .toy import ToyGame

GAMES: dict[str, Callable[[], Game]] = {
    "catan": CatanGame,
    "toy": ToyGame,
}


def get_game(name: str) -> Game:
    try:
        return GAMES[name]()
    except KeyError:
        raise KeyError(f"unknown game {name!r}; registered: {sorted(GAMES)}") from None
