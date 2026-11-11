"""The game interface every rules module implements (spec 3.1.3).

Bots, the runner, the benchmark, the conformance tests and the RL wrapper
only talk to this interface, so the Catan rules can be developed, swapped
or rewritten (e.g. hot paths in Rust, I-6) without touching them.

Conventions:
- Seats are 0..num_players-1.
- A state owns its own RNG, so (settings, seed) fully determines a game
  played with the same moves, and copy() carries the RNG along.
- apply() returns a NEW state and never mutates the input.
- Moves are small immutable, hashable values (tuples or frozen dataclasses).
"""

from __future__ import annotations

import copy
import random
from abc import ABC, abstractmethod
from typing import Generic, Hashable, Sequence, TypeVar

from .settings import GameSettings

S = TypeVar("S")  # full (omniscient) state
V = TypeVar("V")  # one seat's view of the state
M = TypeVar("M", bound=Hashable)  # a move


class IllegalMove(ValueError):
    """A move rejected by the rules. `reason` is meant for logs and the UI."""

    def __init__(self, move: object, reason: str) -> None:
        super().__init__(f"illegal move {move!r}: {reason}")
        self.move = move
        self.reason = reason


class Game(ABC, Generic[S, V, M]):
    name: str = "game"

    # ---- required ----------------------------------------------------------

    @abstractmethod
    def new_game(self, settings: GameSettings, seed: int) -> S:
        """Fresh state. Should call settings.require_supported(...) first."""

    @abstractmethod
    def current_player(self, state: S) -> int | None:
        """Seat whose decision it is (not always the turn player: discards,
        trade responses). None when the game is over."""

    @abstractmethod
    def legal_moves(self, state: S) -> Sequence[M]:
        """All legal moves for current_player(state), in a deterministic order.
        Must be non-empty while the game isn't over."""

    @abstractmethod
    def apply(self, state: S, move: M) -> S:
        """Return the state after `move`. Raise IllegalMove if it isn't legal.
        Chance (dice, draws, steals) is resolved with the state's own RNG."""

    @abstractmethod
    def is_terminal(self, state: S) -> bool: ...

    @abstractmethod
    def winner(self, state: S) -> int | None:
        """Winning seat, or None if not over or ended without a winner (turn cap)."""

    @abstractmethod
    def view_for(self, state: S, seat: int) -> V:
        """What `seat` may know (FR-05). Must be built by copying, never hold a
        reference into `state`, so hidden data can't leak through it."""

    # ---- optional, with defaults --------------------------------------------

    def num_players(self, state: S) -> int:
        return state.settings.num_players  # type: ignore[attr-defined]

    def copy(self, state: S) -> S:
        """Override with a fast hand-written copy; search calls this a lot."""
        return copy.deepcopy(state)

    def returns(self, state: S) -> list[float]:
        """Per-seat payoff at a terminal state: 1 for the winner, 0 otherwise."""
        w = self.winner(state)
        return [1.0 if seat == w else 0.0 for seat in range(self.num_players(state))]

    def determinize(self, view: V, rng: random.Random) -> S:
        """Sample a full state consistent with `view` (for ISMCTS / rollout bots)."""
        raise NotImplementedError(f"{self.name} does not implement determinize()")

    def legal_moves_from_view(self, view: V) -> Sequence[M]:
        """Legal moves computed from the actor's view alone. Legality should only
        depend on what the actor knows; the default goes via determinize()."""
        return self.legal_moves(self.determinize(view, random.Random(0)))

    # ---- chance outcomes (optional; needed by expectimax / whole-turn search) ----
    #
    # apply() samples chance with the state's RNG. These let a search instead
    # branch on every outcome with its probability: each roll total, each card a
    # steal could take, each card a dev-card draw could give. Chance is attached
    # to the move that causes it, so the runner, bots and the RL env don't change.
    #
    # Contract (checked by testing.check_chance):
    # - chance_outcomes(state, move) lists distinct, hashable outcomes with
    #   probabilities > 0 that sum to 1. A move with no chance gives ((None, 1.0),).
    #   If one move has several chance events, the outcome is a tuple of them.
    # - Probabilities come from what the state says is still possible (cards left
    #   in a deck, cards in a victim's hand, the dice model), never from a
    #   pre-shuffled order, so a hidden deck order is not part of the state.
    # - apply_chance(state, move, outcome) is apply() with chance forced to
    #   `outcome`. It neither uses nor advances the state's RNG, and raises
    #   IllegalMove for an illegal move or an outcome that isn't listed.
    # - apply(state, move) equals apply_chance(state, move, o) for one listed
    #   outcome o, apart from the RNG.

    def chance_outcomes(self, state: S, move: M) -> Sequence[tuple[Hashable, float]]:
        """Every way chance can resolve `move` from `state`, as (outcome, probability)."""
        raise NotImplementedError(f"{self.name} does not implement chance_outcomes()")

    def apply_chance(self, state: S, move: M, outcome: Hashable) -> S:
        """apply() with chance forced to `outcome` (one listed by chance_outcomes)."""
        raise NotImplementedError(f"{self.name} does not implement apply_chance()")

    def chance_children(self, state: S, move: M) -> list[tuple[Hashable, float, S]]:
        """(outcome, probability, next state) for every outcome of `move`. Recurse on
        the children to look several rolls ahead (expectimax)."""
        return [(o, p, self.apply_chance(state, move, o)) for o, p in self.chance_outcomes(state, move)]
