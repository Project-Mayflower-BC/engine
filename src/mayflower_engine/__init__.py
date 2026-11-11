"""Project Mayflower engine harness.

The rules of a game live behind `Game`; everything else (bots, runner,
benchmarks, conformance tests, RL env) is written against that interface.
"""

from .bots import Bot, FlatMonteCarloBot, RandomBot
from .game import Game, IllegalMove
from .games import GAMES, get_game
from .runner import BotError, GameResult, MoveLimitExceeded, play_game
from .settings import GameSettings, SettingsError

__all__ = [
    "GAMES",
    "Bot",
    "BotError",
    "FlatMonteCarloBot",
    "Game",
    "GameResult",
    "GameSettings",
    "IllegalMove",
    "MoveLimitExceeded",
    "RandomBot",
    "SettingsError",
    "get_game",
    "play_game",
]
