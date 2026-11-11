"""Play complete games between bots (self-play, benchmarks, FR-06 checks)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Sequence

from .bots.base import Bot
from .game import Game, IllegalMove
from .settings import GameSettings


class BotError(RuntimeError):
    """A bot returned a move that wasn't in the legal move list."""


class MoveLimitExceeded(RuntimeError):
    """The game didn't end within max_moves; almost always a rules bug."""


@dataclass
class GameResult:
    seed: int
    winner: int | None
    returns: list[float]
    num_moves: int
    seconds: float
    moves: list[tuple[int, Any]] = field(default_factory=list)  # (seat, move)
    timeouts: dict[int, int] = field(default_factory=dict)  # seat -> moves over time_limit


def play_game(
    game: Game,
    bots: Sequence[Bot],
    settings: GameSettings,
    seed: int,
    *,
    time_limit: float | None = None,
    max_moves: int = 100_000,
    record_moves: bool = True,
) -> GameResult:
    """Play one game. bots[i] plays seat i.

    time_limit is checked after each move and counted in `timeouts`; an
    in-process bot can't be pre-empted (run bots in worker processes for a
    hard limit).
    """
    if len(bots) != settings.num_players:
        raise ValueError(f"need {settings.num_players} bots, got {len(bots)}")

    start = time.perf_counter()
    state = game.new_game(settings, seed)
    for seat, bot in enumerate(bots):
        bot.reset(seat, settings, seed)

    moves: list[tuple[int, Any]] = []
    timeouts: dict[int, int] = {}
    n = 0
    while not game.is_terminal(state):
        if n >= max_moves:
            raise MoveLimitExceeded(f"seed {seed}: no result after {max_moves} moves")
        seat = game.current_player(state)
        legal = game.legal_moves(state)
        view = game.view_for(state, seat)

        t0 = time.perf_counter()
        move = bots[seat].choose_move(view, legal, time_limit)
        if time_limit is not None and time.perf_counter() - t0 > time_limit:
            timeouts[seat] = timeouts.get(seat, 0) + 1

        if move not in legal:
            raise BotError(f"seed {seed}: bot {bots[seat].name!r} (seat {seat}) chose illegal move {move!r}")
        try:
            state = game.apply(state, move)
        except IllegalMove as e:
            raise AssertionError(f"seed {seed}: move {move!r} was listed as legal but apply() rejected it") from e
        if record_moves:
            moves.append((seat, move))
        n += 1

    return GameResult(
        seed=seed,
        winner=game.winner(state),
        returns=game.returns(state),
        num_moves=n,
        seconds=time.perf_counter() - start,
        moves=moves,
        timeouts=timeouts,
    )
