"""Catan belief tracker: every resource hand the opponents could hold.

One tracker belongs to one viewer and reads that viewer's event log. It keeps
a set of weighted *worlds*. A world is one full assignment of resource hands
to every seat (the viewer's own hand is always exact). Public events
(production, builds, trades, discards, monopoly, Year of Plenty) change every
world the same way. A steal the viewer didn't see branches each world into one
world per resource the victim could have lost, weighted by how many of that
resource the victim held. Worlds that an event makes impossible are dropped:
a player who builds a city must have held 3 ore, a player who accepts a trade
can pay for it, a monopoly reveals exactly how many cards each player had.
Identical worlds are merged.

So uncertainty from a hidden steal resolves by itself when the cards are
spent, which is the rule other trackers (e.g. glasperfan/explorer) code by
hand, and the probabilities stay exact. Worlds are capped at MAX_WORLDS;
beyond that the least likely are dropped (`truncated` says if that happened).
In 1v1 work the exact tracker peaked at ~750 hypotheses (ARCHITECTURE 5.4.8).

The bank is tracked from public events too, so it is known exactly even with
hide_bank_cards. Development cards are tracked by `DevCardTracker`.
"""

from __future__ import annotations

import random
from typing import Hashable

from ...belief import BeliefError, BeliefTracker
from .board import Board
from .constants import BANK_SIZE, CITY_COST, DEV_CARD_COST, ROAD_COST, SETTLEMENT_COST
from .devcards import DevCardTracker
from .topology import HEX_CORNERS

MAX_WORLDS = 4096
_COSTS = {"road": ROAD_COST, "settlement": SETTLEMENT_COST, "city": CITY_COST}

Hand = tuple[int, int, int, int, int]
World = tuple[Hand, ...]


def _add(hand: Hand, delta) -> Hand:
    return tuple(h + d for h, d in zip(hand, delta))  # type: ignore[return-value]


class CatanBelief(BeliefTracker):
    def __init__(self, num_players: int, viewer: int, board: Board) -> None:
        self.n = num_players
        self.viewer = viewer
        self.board = board
        self.worlds: dict[World, float] = {tuple((0,) * 5 for _ in range(num_players)): 1.0}
        self.bank = [BANK_SIZE] * 5
        self.dev = DevCardTracker(num_players, viewer)
        self.turn = 0
        self.turn_player = 0
        self.robber = board.desert
        self.corner_owner: dict[int, int] = {}
        self.truncated = False
        self.events_seen = 0
        self._pending_steal: tuple[int, int] | None = None
        self._offer: tuple | None = None

    # ---- world operations ------------------------------------------------------------

    def _map(self, fn) -> None:
        """Apply fn(world) -> world or None (None drops it) to every world."""
        new: dict[World, float] = {}
        for world, w in self.worlds.items():
            out = fn(world)
            if out is not None and all(c >= 0 for hand in out for c in hand):
                new[out] = new.get(out, 0.0) + w
        if not new:
            raise BeliefError(f"seat {self.viewer}'s tracker: no possible hands left (event {self.events_seen})")
        self.worlds = new

    def _change(self, seat: int, delta) -> None:
        self._map(lambda world: world[:seat] + (_add(world[seat], delta),) + world[seat + 1:])

    def _require(self, seat: int, need) -> None:
        self._map(lambda world: world if all(h >= c for h, c in zip(world[seat], need)) else None)

    def _branch_steal(self, thief: int, victim: int) -> None:
        new: dict[World, float] = {}
        for world, w in self.worlds.items():
            hand = world[victim]
            total = sum(hand)
            if not total:
                continue
            for r in range(5):
                if hand[r]:
                    lose = tuple(-1 if i == r else 0 for i in range(5))
                    gain = tuple(1 if i == r else 0 for i in range(5))
                    out = list(world)
                    out[victim] = _add(hand, lose)
                    out[thief] = _add(out[thief], gain)
                    key = tuple(out)
                    new[key] = new.get(key, 0.0) + w * hand[r] / total
        if not new:
            raise BeliefError(f"seat {self.viewer}'s tracker: a steal from seat {victim}, who holds no cards")
        if len(new) > MAX_WORLDS:
            keep = sorted(new.items(), key=lambda kv: kv[1], reverse=True)[:MAX_WORLDS]
            new = dict(keep)
            self.truncated = True
        total_w = sum(new.values())
        self.worlds = {k: v / total_w for k, v in new.items()}

    def _normalise(self) -> None:
        total = sum(self.worlds.values())
        if total > 0:
            self.worlds = {k: v / total for k, v in self.worlds.items()}

    # ---- events --------------------------------------------------------------------------

    def update(self, event: tuple) -> None:
        self.events_seen += 1
        kind = event[0]
        neg = lambda v: tuple(-x for x in v)  # noqa: E731
        if kind == "build":
            _, seat, piece, where, paid = event
            if paid:
                cost = _COSTS[piece]
                self._change(seat, neg(cost))
                self._bank(cost)
            if piece in ("settlement", "city"):
                self.corner_owner[where] = seat
        elif kind == "gain":
            _, seat, amounts, _source = event
            self._change(seat, amounts)
            self._bank(neg(amounts))
        elif kind == "discard":
            _, seat, r = event
            self._change(seat, tuple(-1 if i == r else 0 for i in range(5)))
            self.bank[r] += 1
        elif kind == "robber":
            _, thief, hex_id, victim = event
            self.robber = hex_id
            if victim is not None:
                if self.viewer in (thief, victim):
                    self._pending_steal = (thief, victim)  # the private "stolen" event says what
                else:
                    self._branch_steal(thief, victim)
        elif kind == "stolen":
            _, thief, victim, r = event
            one = tuple(1 if i == r else 0 for i in range(5))
            self._change(victim, neg(one))
            self._change(thief, one)
            self._pending_steal = None
        elif kind == "buy_dev":
            seat = event[1]
            self._change(seat, neg(DEV_CARD_COST))
            self._bank(DEV_CARD_COST)
            if seat != self.viewer:
                self.dev.bought(seat, self.turn)
        elif kind == "drew":
            _, seat, card = event
            self.dev.bought(seat, self.turn, card)
        elif kind == "play_dev":
            _, seat, card = event
            self.dev.played(seat, card, self.turn)
        elif kind == "take":
            _, seat, r = event
            self._change(seat, tuple(1 if i == r else 0 for i in range(5)))
            self.bank[r] -= 1
        elif kind == "monopoly":
            _, seat, r, amounts = event

            def mono(world: World) -> World | None:
                out = list(world)
                for o in range(self.n):
                    if o == seat:
                        continue
                    if world[o][r] != amounts[o]:
                        return None  # the monopoly shows exactly what each player held
                    out[o] = tuple(0 if i == r else c for i, c in enumerate(world[o]))
                out[seat] = tuple(c + sum(amounts) if i == r else c for i, c in enumerate(world[seat]))
                return tuple(out)

            self._map(mono)
        elif kind == "maritime":
            _, seat, give, rate, get = event
            delta = [0] * 5
            delta[give] -= rate
            delta[get] += 1
            self._change(seat, delta)
            self._bank(neg(delta))
        elif kind == "offer":
            _, seat, give, _get = event
            self._require(seat, give)  # an offerer must hold what it offers
            self._offer = event
        elif kind == "accept":
            seat = event[1]
            self._require(seat, self._offer[3])
        elif kind == "counter":
            _, seat, _give, get = event
            self._require(seat, get)  # a counter's sender must hold what it would hand over
        elif kind == "trade":
            _, a, b, give, get = event
            delta = tuple(g - x for g, x in zip(get, give))
            self._change(a, delta)
            self._change(b, neg(delta))
        elif kind == "turn":
            _, seat, turn = event
            self.turn_player, self.turn = seat, turn
        elif kind == "end_turn":
            seat = event[1]
            on_seat = any(self.corner_owner.get(c) == seat for c in HEX_CORNERS[self.robber])
            self.dev.turn_ended(seat, self.turn, on_seat)
        self._normalise()

    def _bank(self, delta) -> None:
        for r in range(5):
            self.bank[r] += delta[r]

    # ---- queries -------------------------------------------------------------------------

    def possible_hands(self, seat: int) -> dict[Hashable, float]:
        out: dict[Hand, float] = {}
        for world, w in self.worlds.items():
            out[world[seat]] = out.get(world[seat], 0.0) + w
        return out

    def expected_hand(self, seat: int) -> tuple[float, ...]:
        exp = [0.0] * 5
        for world, w in self.worlds.items():
            for r in range(5):
                exp[r] += w * world[seat][r]
        return tuple(exp)

    def hand_range(self, seat: int) -> tuple[tuple[int, int], ...]:
        """(fewest, most) of each resource `seat` could hold, for display."""
        hands = list(self.possible_hands(seat))
        return tuple((min(h[r] for h in hands), max(h[r] for h in hands)) for r in range(5))

    def sample(self, rng: random.Random) -> list[Hand]:
        worlds = list(self.worlds)
        if len(worlds) == 1:
            return list(worlds[0])
        weights = [self.worlds[w] for w in worlds]
        return list(rng.choices(worlds, weights=weights)[0])

    def sample_dev_hands(self, rng: random.Random) -> list[list[int]]:
        dealt = self.dev.sample_hands(rng)
        return [dealt.get(seat, [0] * 5) for seat in range(self.n)]

    def copy(self) -> CatanBelief:
        new = CatanBelief.__new__(CatanBelief)
        new.__dict__.update(self.__dict__)
        new.worlds = dict(self.worlds)
        new.bank = self.bank[:]
        new.corner_owner = dict(self.corner_owner)
        import copy as _copy

        new.dev = _copy.deepcopy(self.dev)
        return new


def build_tracker(view) -> CatanBelief:
    """A tracker fed every event in `view.events`."""
    tracker = CatanBelief(view.settings.num_players, view.seat, view.board)
    for event in view.events:
        tracker.update(event)
    return tracker


# determinize() is called many times on the same and on growing views, so the
# latest tracker per (seat, event stream) is kept and extended with only the new
# events. Streams are append-only (EventLog forks a stream instead of rewriting
# it), so a tracker for a prefix stays valid. Each entry keeps a reference to its
# stream, so the id can't be reused while the entry exists.
_CACHE: dict[tuple[int, int], tuple[object, int, CatanBelief]] = {}
_CACHE_SIZE = 64


def tracker_for(view) -> CatanBelief:
    events = view.events
    stream = getattr(events, "_stream", None)
    n = len(events)
    if stream is None:
        return build_tracker(view)
    key = (view.seat, id(stream))
    hit = _CACHE.get(key)
    if hit is not None and hit[0] is stream and hit[1] <= n:
        _, done, tracker = hit
        if done == n:
            return tracker
        tracker = tracker.copy()
        for event in events[done:n]:
            tracker.update(event)
    else:
        tracker = build_tracker(view)
    if key not in _CACHE and len(_CACHE) >= _CACHE_SIZE:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = (stream, n, tracker)
    return tracker
