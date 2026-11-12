"""Belief-tracker interface (ARCHITECTURE 5.1, FR-03 / FR-05).

A tracker belongs to one viewer and is fed only the events that viewer saw.
It keeps the hidden hands that are still possible, with weights, and answers:

- `update(event)`: apply one event from the viewer's log.
- `possible_hands(seat)`: {hand: probability} for one seat.
- `sample(rng)`: one full assignment of hidden hands, for `determinize`.

Each game supplies its own tracker (Catan: games/catan/belief.py).
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from typing import Hashable


class BeliefError(ValueError):
    """The events contradict every hand the tracker thought possible."""


class BeliefTracker(ABC):
    @abstractmethod
    def update(self, event: tuple) -> None: ...

    @abstractmethod
    def possible_hands(self, seat: int) -> dict[Hashable, float]: ...

    @abstractmethod
    def sample(self, rng: random.Random) -> list: ...
