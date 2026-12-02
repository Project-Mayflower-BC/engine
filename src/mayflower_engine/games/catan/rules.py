"""Catan base-game rules (docs/RULES.md), behind the `Game` interface.

Moves are small tuples, listed in a fixed order:

    ("settlement", corner)  ("road", edge)  ("city", corner)
    ("roll",)  ("discard", resource)  ("robber", hex, victim or None)
    ("buy_dev",)  ("knight",)  ("road_building",)  ("year_of_plenty",)  ("monopoly", resource)
    ("take", resource)                       one Year of Plenty pick
    ("maritime", give, get)                  at the best rate the player has for `give`
    ("offer", give5, get5)  ("accept",)  ("reject",)  ("counter", give5, get5)
    ("confirm", partner)  ("take_counter", seat)  ("cancel",)
    ("end",)

Trading: the turn player offers; every other player in turn accepts, rejects
or counters with changed terms (once per offer; options["counter_offers"],
on by default); then the turn player trades with an acceptor, takes a
counter, or cancels. A new offer after that is the counter to a counter, so a
negotiation can go back and forth until max_trade_offers_per_turn runs out.
Offers and counters are always written from the turn player's side: `give`
is what the turn player gives.

Chat is not a move: `say(state, seat, text)` adds a public ("chat", ...)
event at any time, for any seat, without changing the game.

`legal_moves` lists a small menu of player-trade offers (one resource type per
side, 1:1, 2:1 or 1:2), because that's what people mostly offer and it keeps
the move list short. `apply` accepts any offer the rules allow (several types
per side, up to options["max_trade_cards_per_side"] cards), so a recorded human
trade replays even though bots don't propose it.

Chance is attached to the move that causes it (game.py): the roll total, the
resource a robber steal takes, the card a development-card purchase draws.

Events (see `docs/WORKLOG.md` for the full list) are tuples; the only private
ones are a stolen card ("stolen", thief, victim, resource) and a drawn
development card ("drew", seat, card).
"""

from __future__ import annotations

import random
from typing import Hashable, Sequence

from ...dice import RandomDice, make_dice
from ...events import EventLog
from ...game import Game, IllegalMove
from ...settings import GameSettings
from . import state as S
from .board import Board, board_for
from .constants import (
    AWARD_VP, BANK_SIZE, CITY_COST, DEFAULT_MAX_TRADE_CARDS_PER_SIDE, DESERT, DEV_CARD_COST, DEV_DECK, GENERIC,
    KNIGHT, LARGEST_ARMY_MIN, LONGEST_ROAD_MIN, MAX_CITIES, MAX_ROADS, MAX_SETTLEMENTS, MONOPOLY, ROAD_BUILDING,
    ROAD_COST, SETTLEMENT_COST, VICTORY_POINT, YEAR_OF_PLENTY,
)
from .state import CatanState, CatanView, Streams
from .topology import (
    CORNER_EDGES, CORNER_HEXES, CORNER_NEIGHBORS, EDGE_CORNERS, HEX_CORNERS, NUM_CORNERS, NUM_EDGES, NUM_HEXES,
)

R5 = range(5)
EMPTY = S.EMPTY

ROLL = ("roll",)
END = ("end",)
BUY_DEV = ("buy_dev",)
KNIGHT_MOVE = ("knight",)
ROAD_BUILDING_MOVE = ("road_building",)
YEAR_OF_PLENTY_MOVE = ("year_of_plenty",)
ACCEPT = ("accept",)
REJECT = ("reject",)
CANCEL = ("cancel",)

# The offers bots are shown: (cards given, cards asked), one resource type each.
OFFER_SIZES = ((1, 1), (2, 1), (1, 2))

_SAMPLE = object()  # apply(): let the state's RNG streams decide chance


def settlement(corner: int) -> tuple:
    return ("settlement", corner)


def road(edge: int) -> tuple:
    return ("road", edge)


def city(corner: int) -> tuple:
    return ("city", corner)


def discard(resource: int) -> tuple:
    return ("discard", resource)


def robber(hex_id: int, victim: int | None) -> tuple:
    return ("robber", hex_id, victim)


def monopoly(resource: int) -> tuple:
    return ("monopoly", resource)


def take(resource: int) -> tuple:
    return ("take", resource)


def maritime(give: int, get: int) -> tuple:
    return ("maritime", give, get)


def offer(give: Sequence[int], get: Sequence[int]) -> tuple:
    return ("offer", tuple(give), tuple(get))


def confirm(partner: int) -> tuple:
    return ("confirm", partner)


def counter(give: Sequence[int], get: Sequence[int]) -> tuple:
    """A counter-offer, from the turn player's side: the turn player would give `give`."""
    return ("counter", tuple(give), tuple(get))


def take_counter(seat: int) -> tuple:
    return ("take_counter", seat)


MAX_CHAT_LENGTH = 500


def one_hot(resource: int, n: int = 1) -> tuple[int, ...]:
    return tuple(n if r == resource else 0 for r in R5)


# ---- helpers that only read the state ---------------------------------------------


def public_vp(s: CatanState | CatanView, seat: int) -> int:
    on_board = (MAX_SETTLEMENTS - s.settlements_left[seat]) + 2 * (MAX_CITIES - s.cities_left[seat])
    return on_board + AWARD_VP * (s.longest_road == seat) + AWARD_VP * (s.largest_army == seat)


def total_vp(s: CatanState, seat: int) -> int:
    return public_vp(s, seat) + s.dev_hands[seat][VICTORY_POINT]


def can_afford(hand: Sequence[int], cost: Sequence[int]) -> bool:
    return all(h >= c for h, c in zip(hand, cost))


def road_ok(s: CatanState | CatanView, seat: int, e: int) -> bool:
    """`seat` may build a road on empty edge `e`: it touches the seat's building, or
    the seat's road through a corner no opponent has built on (RULES.md 8)."""
    if s.edge_owner[e] != EMPTY:
        return False
    for c in EDGE_CORNERS[e]:
        owner = s.corner_owner[c]
        if owner == seat:
            return True
        if owner == EMPTY and any(s.edge_owner[o] == seat for o in CORNER_EDGES[c] if o != e):
            return True
    return False


def legal_road_edges(s: CatanState | CatanView, seat: int) -> list[int]:
    return [e for e in range(NUM_EDGES) if road_ok(s, seat, e)]


def distance_ok(s: CatanState | CatanView, c: int) -> bool:
    return s.corner_owner[c] == EMPTY and all(s.corner_owner[n] == EMPTY for n in CORNER_NEIGHBORS[c])


def legal_settlement_corners(s: CatanState | CatanView, seat: int) -> list[int]:
    return [
        c for c in range(NUM_CORNERS)
        if distance_ok(s, c) and any(s.edge_owner[e] == seat for e in CORNER_EDGES[c])
    ]


def trade_rates(s: CatanState | CatanView, seat: int) -> tuple[int, ...]:
    rates = [4] * 5
    ports = {s.board.corner_port[c] for c in range(NUM_CORNERS) if s.corner_owner[c] == seat}
    if GENERIC in ports:
        rates = [3] * 5
    for r in R5:
        if r in ports:
            rates[r] = 2
    return tuple(rates)


def longest_road_length(corner_owner: Sequence[int], edge_owner: Sequence[int], seat: int) -> int:
    """Longest trail of `seat`'s roads: no road used twice, corners may repeat, and an
    opponent's building on a corner ends the trail there (RULES.md 10)."""
    adj: dict[int, list[int]] = {}
    for e in range(NUM_EDGES):
        if edge_owner[e] == seat:
            a, b = EDGE_CORNERS[e]
            adj.setdefault(a, []).append(e)
            adj.setdefault(b, []).append(e)
    if not adj:
        return 0
    best = 0
    used: set[int] = set()

    def walk(corner: int, length: int) -> None:
        nonlocal best
        if length > best:
            best = length
        if length and corner_owner[corner] not in (EMPTY, seat):
            return  # an opponent's building breaks the road here
        for e in adj[corner]:
            if e not in used:
                used.add(e)
                a, b = EDGE_CORNERS[e]
                walk(b if a == corner else a, length + 1)
                used.discard(e)

    for c in adj:
        walk(c, 0)
    return best


def robber_targets(s: CatanState | CatanView, mover: int) -> list[tuple]:
    """Legal ("robber", hex, victim) moves for `mover` (RULES.md 6)."""
    n = s.settings.num_players
    protected: set[int] = set()
    if s.settings.friendly_robber:
        protected = {p for p in range(n) if public_vp(s, p) <= s.settings.friendly_robber_vp}

    def owners(h: int) -> set[int]:
        return {s.corner_owner[c] for c in HEX_CORNERS[h] if s.corner_owner[c] != EMPTY}

    hexes = [h for h in range(NUM_HEXES) if h != s.robber and not (owners(h) & protected)]
    no_steal_from = set()
    if not hexes:  # every other hex is blocked: move anywhere, but no steal from protected players
        hexes = [h for h in range(NUM_HEXES) if h != s.robber]
        no_steal_from = protected
    sizes = s.hand_sizes if isinstance(s, CatanView) else [sum(h) for h in s.hands]
    moves = []
    for h in hexes:
        victims = sorted(p for p in owners(h) if p != mover and sizes[p] > 0 and p not in no_steal_from)
        if victims:
            moves.extend(robber(h, v) for v in victims)
        else:
            moves.append(robber(h, None))
    return moves


class CatanGame(Game[CatanState, CatanView, tuple]):
    name = "catan"

    # ---- setup -------------------------------------------------------------------

    def new_game(self, settings: GameSettings, seed: int, board: Board | None = None,
                 first_player: int | None = None) -> CatanState:
        """`board` and `first_player` override the seeded ones (replays, tests)."""
        settings.require_supported(player_counts=range(2, 5), expansions=frozenset({"1v1"}),
                                   dice_modes=("random", "balanced"))
        n = settings.num_players
        if board is None:
            board = board_for(dict(settings.options), seed)
        if first_player is None:
            first_player = random.Random(f"setup:{seed}").randrange(n)
        order = tuple((first_player + k) % n for k in range(n))
        setup_order = order + order[::-1]
        events = EventLog(n)
        events.append(("start", first_player, setup_order))
        return CatanState(
            settings=settings,
            board=board,
            rng=Streams(seed),
            dice=make_dice(settings),
            events=events,
            phase=S.SETUP_SETTLEMENT,
            turn_player=first_player,
            first_player=first_player,
            setup_order=setup_order,
            corner_owner=[EMPTY] * NUM_CORNERS,
            corner_level=[0] * NUM_CORNERS,
            edge_owner=[EMPTY] * NUM_EDGES,
            robber=board.desert,
            hands=[[0] * 5 for _ in range(n)],
            bank=[BANK_SIZE] * 5,
            dev_hands=[[0] * 5 for _ in range(n)],
            dev_new=[0] * 5,
            dev_deck=list(DEV_DECK),
            knights=[0] * n,
            roads_left=[MAX_ROADS] * n,
            settlements_left=[MAX_SETTLEMENTS] * n,
            cities_left=[MAX_CITIES] * n,
            road_length=[0] * n,
            discard_left=[0] * n,
            discard_floor=[0] * n,
        )

    # ---- basic queries -------------------------------------------------------------

    def current_player(self, s: CatanState) -> int | None:
        if s.phase == S.OVER:
            return None
        if s.phase == S.DISCARD:
            n = s.settings.num_players
            for k in range(n):
                seat = (s.turn_player + k) % n
                if s.discard_left[seat]:
                    return seat
        if s.phase == S.TRADE_RESPOND:
            return s.responders[0]
        return s.turn_player

    def is_terminal(self, s: CatanState) -> bool:
        return s.phase == S.OVER

    def winner(self, s: CatanState) -> int | None:
        return s.winner

    # ---- legal moves ---------------------------------------------------------------

    def legal_moves(self, s: CatanState) -> list[tuple]:
        phase = s.phase
        p = s.turn_player
        if phase == S.OVER:
            return []
        if phase == S.SETUP_SETTLEMENT:
            return [settlement(c) for c in range(NUM_CORNERS) if distance_ok(s, c)]
        if phase == S.SETUP_ROAD:
            return [road(e) for e in CORNER_EDGES[s.setup_corner] if s.edge_owner[e] == EMPTY]
        if phase == S.ROLL:
            return [ROLL] + self._dev_plays(s)
        if phase == S.DISCARD:
            seat = self.current_player(s)
            hand, need, floor = s.hands[seat], s.discard_left[seat], s.discard_floor[seat]
            return [discard(r) for r in range(floor, 5) if hand[r] and sum(hand[r:]) >= need]
        if phase == S.ROBBER:
            return robber_targets(s, p)
        if phase == S.ROAD_BUILDING:
            return [road(e) for e in legal_road_edges(s, p)]
        if phase == S.YEAR_OF_PLENTY:
            return [take(r) for r in range(s.yop_floor, 5) if s.bank[r] and sum(s.bank[r:]) >= s.yop_left]
        if phase == S.TRADE_RESPOND:
            seat = s.responders[0]
            moves = ([ACCEPT] if can_afford(s.hands[seat], s.offer[1]) else []) + [REJECT]
            if s.settings.options.get("counter_offers", True):
                hand = s.hands[seat]
                for get in R5:  # what the responder would hand over (the turn player gets)
                    for give in R5:
                        if give == get:
                            continue
                        for n_give, n_get in OFFER_SIZES:
                            m = counter(one_hot(give, n_give), one_hot(get, n_get))
                            if hand[get] >= n_get and (m[1], m[2]) != s.offer:
                                moves.append(m)
            return moves
        if phase == S.TRADE_CONFIRM:
            hand = s.hands[p]
            return ([confirm(a) for a in s.acceptors]
                    + [take_counter(seat) for seat, give, _ in s.counters if can_afford(hand, give)]
                    + [CANCEL])
        return self._main_moves(s)

    def _playable(self, s: CatanState, card: int) -> bool:
        return s.dev_hands[s.turn_player][card] - s.dev_new[card] > 0

    def _dev_plays(self, s: CatanState) -> list[tuple]:
        if s.dev_played_turn:
            return []
        p = s.turn_player
        moves = []
        if self._playable(s, KNIGHT):
            moves.append(KNIGHT_MOVE)
        if self._playable(s, ROAD_BUILDING) and s.roads_left[p] and legal_road_edges(s, p):
            moves.append(ROAD_BUILDING_MOVE)
        if self._playable(s, YEAR_OF_PLENTY) and sum(s.bank):
            moves.append(YEAR_OF_PLENTY_MOVE)
        if self._playable(s, MONOPOLY):
            moves.extend(monopoly(r) for r in R5)
        return moves

    def _main_moves(self, s: CatanState) -> list[tuple]:
        p = s.turn_player
        hand = s.hands[p]
        moves: list[tuple] = []
        if s.roads_left[p] and can_afford(hand, ROAD_COST):
            moves.extend(road(e) for e in legal_road_edges(s, p))
        if s.settlements_left[p] and can_afford(hand, SETTLEMENT_COST):
            moves.extend(settlement(c) for c in legal_settlement_corners(s, p))
        if s.cities_left[p] and can_afford(hand, CITY_COST):
            moves.extend(city(c) for c in range(NUM_CORNERS)
                         if s.corner_owner[c] == p and s.corner_level[c] == S.SETTLEMENT)
        if sum(s.dev_deck) and can_afford(hand, DEV_CARD_COST):
            moves.append(BUY_DEV)
        moves.extend(self._dev_plays(s))
        rates = trade_rates(s, p)
        for give in R5:
            if hand[give] >= rates[give]:
                moves.extend(maritime(give, get) for get in R5 if get != give and s.bank[get])
        if s.offers_made < s.settings.max_trade_offers_per_turn:
            for give in R5:
                for get in R5:
                    if get == give:
                        continue
                    for n_give, n_get in OFFER_SIZES:
                        if hand[give] >= n_give:
                            moves.append(offer(one_hot(give, n_give), one_hot(get, n_get)))
        moves.append(END)
        return moves

    def _terms_ok(self, s: CatanState, move: tuple) -> bool:
        """Any offer or counter the rules allow, not just the menu (RULES.md 7)."""
        if len(move) != 3:
            return False
        if move[0] == "offer":
            if s.phase != S.MAIN or s.offers_made >= s.settings.max_trade_offers_per_turn:
                return False
            payer, pays = s.turn_player, 1
        else:  # counter
            if s.phase != S.TRADE_RESPOND or not s.settings.options.get("counter_offers", True):
                return False
            if (move[1], move[2]) == s.offer:
                return False
            payer, pays = s.responders[0], 2
        give, get = move[1], move[2]
        if not (isinstance(give, tuple) and isinstance(get, tuple) and len(give) == 5 and len(get) == 5):
            return False
        if any(not isinstance(x, int) or x < 0 for x in give + get):
            return False
        cap = s.settings.options.get("max_trade_cards_per_side", DEFAULT_MAX_TRADE_CARDS_PER_SIDE)
        if not (1 <= sum(give) <= cap and 1 <= sum(get) <= cap):
            return False  # no gifts
        if any(give[r] and get[r] for r in R5):
            return False  # no like-for-like
        return can_afford(s.hands[payer], move[pays])

    def _check_legal(self, s: CatanState, move: tuple) -> None:
        if isinstance(move, tuple) and move and move[0] in ("offer", "counter") and self._terms_ok(s, move):
            return
        if move not in self.legal_moves(s):
            raise IllegalMove(move, f"not legal for seat {self.current_player(s)} in phase {s.phase!r}")

    # ---- chance ------------------------------------------------------------------------

    def _outcomes(self, s: CatanState, move: tuple) -> tuple[tuple[Hashable, float], ...]:
        kind = move[0]
        if kind == "roll":
            return tuple(s.dice.outcomes(s.turn_player))
        if kind == "robber" and move[2] is not None:
            hand = s.hands[move[2]]
            total = sum(hand)
            return tuple((r, hand[r] / total) for r in R5 if hand[r])
        if kind == "buy_dev":
            total = sum(s.dev_deck)
            return tuple((c, n / total) for c, n in enumerate(s.dev_deck) if n)
        return ((None, 1.0),)

    def chance_outcomes(self, s: CatanState, move: tuple) -> tuple[tuple[Hashable, float], ...]:
        self._check_legal(s, move)
        return self._outcomes(s, move)

    def apply_chance(self, s: CatanState, move: tuple, outcome: Hashable) -> CatanState:
        """For a roll, `outcome` may also be (total, (die1, die2)): replays use it to
        keep the exact dice. It must still be a listed total."""
        self._check_legal(s, move)
        if move == ROLL and isinstance(outcome, tuple) and len(outcome) == 2 and isinstance(outcome[1], tuple):
            if outcome[0] not in dict(self._outcomes(s, move)):
                raise IllegalMove(move, f"roll {outcome[0]!r} can't happen with these dice")
            return self._apply(s, move, outcome)
        if outcome not in dict(self._outcomes(s, move)):
            raise IllegalMove(move, f"chance outcome {outcome!r} can't happen here")
        return self._apply(s, move, outcome)

    def apply(self, s: CatanState, move: tuple) -> CatanState:
        self._check_legal(s, move)
        return self._apply(s, move, _SAMPLE)

    @staticmethod
    def _sample(outcomes: Sequence[tuple[Hashable, float]], rng: random.Random) -> Hashable:
        t = rng.random()
        for o, p in outcomes:
            t -= p
            if t < 0:
                return o
        return outcomes[-1][0]

    # ---- apply -----------------------------------------------------------------------

    def _apply(self, state: CatanState, move: tuple, outcome: Hashable) -> CatanState:
        s = self.copy(state)
        kind = move[0]
        p = s.turn_player
        log = s.events.append
        phase = s.phase

        if phase == S.SETUP_SETTLEMENT:
            c = move[1]
            self._place_settlement(s, p, c)
            s.setup_corner = c
            s.phase = S.SETUP_ROAD
            log(("build", p, "settlement", c, False))
            if s.setup_step >= s.settings.num_players:  # second round: starting resources
                gained = [0] * 5
                for h in CORNER_HEXES[c]:
                    t = s.board.hex_terrain[h]
                    if t != DESERT:
                        gained[t] += 1
                self._gain(s, p, gained)
                if sum(gained):
                    log(("gain", p, tuple(gained), "setup"))
            self._update_longest_road(s)
        elif phase == S.SETUP_ROAD:
            e = move[1]
            s.edge_owner[e] = p
            s.roads_left[p] -= 1
            log(("build", p, "road", e, False))
            self._update_longest_road(s)
            s.setup_step += 1
            s.setup_corner = -1
            if s.setup_step == len(s.setup_order):
                s.turn_player = s.first_player
                s.phase = S.ROLL
                log(("turn", s.turn_player, s.turn))
            else:
                s.turn_player = s.setup_order[s.setup_step]
                s.phase = S.SETUP_SETTLEMENT
        elif kind == "roll":
            given_pair = None
            if outcome is _SAMPLE:
                total = self._sample(self._outcomes(s, move), s.rng.dice)
            elif isinstance(outcome, tuple):
                total, given_pair = outcome
            else:
                total = outcome
            pair = s.dice.observe(total, p, given_pair)
            s.rolled = pair
            log(("roll", p, total, pair))
            if total == 7:
                limit = s.settings.discard_limit
                for seat in range(s.settings.num_players):
                    size = sum(s.hands[seat])
                    s.discard_left[seat] = size // 2 if size > limit else 0
                    s.discard_floor[seat] = 0
                s.return_phase = S.MAIN
                s.phase = S.DISCARD if any(s.discard_left) else S.ROBBER
            else:
                self._produce(s, total)
                s.phase = S.MAIN
        elif kind == "discard":
            seat = self.current_player(s)
            r = move[1]
            s.hands[seat][r] -= 1
            s.bank[r] += 1
            s.discard_left[seat] -= 1
            s.discard_floor[seat] = r
            log(("discard", seat, r))
            if not any(s.discard_left):
                s.discard_floor = [0] * s.settings.num_players
                s.phase = S.ROBBER
        elif kind == "robber":
            h, victim = move[1], move[2]
            s.robber = h
            log(("robber", p, h, victim))
            if victim is not None:
                r = self._sample(self._outcomes(state, move), s.rng.steal) if outcome is _SAMPLE else outcome
                s.hands[victim][r] -= 1
                s.hands[p][r] += 1
                log(("stolen", p, victim, r), {p, victim})
            s.phase = s.return_phase
        elif kind == "buy_dev":
            self._pay(s, p, DEV_CARD_COST)
            card = self._sample(self._outcomes(state, move), s.rng.dev) if outcome is _SAMPLE else outcome
            s.dev_deck[card] -= 1
            s.dev_hands[p][card] += 1
            s.dev_new[card] += 1
            log(("buy_dev", p))
            log(("drew", p, card), {p})
        elif kind == "knight":
            self._play_dev(s, p, KNIGHT)
            s.knights[p] += 1
            if s.knights[p] >= LARGEST_ARMY_MIN and (
                s.largest_army == EMPTY or s.knights[p] > s.knights[s.largest_army]
            ) and s.largest_army != p:
                s.largest_army = p
                log(("largest_army", p, s.knights[p]))
            s.return_phase = phase
            s.phase = S.ROBBER
        elif kind == "road_building":
            self._play_dev(s, p, ROAD_BUILDING)
            s.free_roads = min(2, s.roads_left[p])
            s.return_phase = phase
            s.phase = S.ROAD_BUILDING
        elif kind == "year_of_plenty":
            self._play_dev(s, p, YEAR_OF_PLENTY)
            s.yop_left = min(2, sum(s.bank))
            s.yop_floor = 0
            s.return_phase = phase
            s.phase = S.YEAR_OF_PLENTY
        elif kind == "take":
            r = move[1]
            s.bank[r] -= 1
            s.hands[p][r] += 1
            s.yop_left -= 1
            s.yop_floor = r
            log(("take", p, r))
            if not s.yop_left or not any(s.bank[r:]):
                s.yop_left = 0
                s.phase = s.return_phase
        elif kind == "monopoly":
            self._play_dev(s, p, MONOPOLY)
            r = move[1]
            amounts = [0] * s.settings.num_players
            for seat in range(s.settings.num_players):
                if seat != p:
                    amounts[seat] = s.hands[seat][r]
                    s.hands[seat][r] = 0
            s.hands[p][r] += sum(amounts)
            log(("monopoly", p, r, tuple(amounts)))
        elif kind == "road":
            e = move[1]
            free = phase == S.ROAD_BUILDING
            if not free:
                self._pay(s, p, ROAD_COST)
            s.edge_owner[e] = p
            s.roads_left[p] -= 1
            log(("build", p, "road", e, not free))
            self._update_longest_road(s)
            if free:
                s.free_roads -= 1
                if not s.free_roads or not s.roads_left[p] or not legal_road_edges(s, p):
                    s.free_roads = 0
                    s.phase = s.return_phase
        elif kind == "settlement":
            c = move[1]
            self._pay(s, p, SETTLEMENT_COST)
            self._place_settlement(s, p, c)
            log(("build", p, "settlement", c, True))
            self._update_longest_road(s)
        elif kind == "city":
            c = move[1]
            self._pay(s, p, CITY_COST)
            s.corner_level[c] = S.CITY
            s.cities_left[p] -= 1
            s.settlements_left[p] += 1
            log(("build", p, "city", c, True))
        elif kind == "maritime":
            give, get = move[1], move[2]
            rate = trade_rates(s, p)[give]
            s.hands[p][give] -= rate
            s.bank[give] += rate
            s.bank[get] -= 1
            s.hands[p][get] += 1
            log(("maritime", p, give, rate, get))
        elif kind == "offer":
            s.offers_made += 1
            s.offer = (move[1], move[2])
            n = s.settings.num_players
            s.responders = tuple((p + k) % n for k in range(1, n))
            s.acceptors = ()
            s.counters = ()
            s.phase = S.TRADE_RESPOND
            log(("offer", p, move[1], move[2]))
        elif kind in ("accept", "reject", "counter"):
            seat = s.responders[0]
            if kind == "accept":
                s.acceptors += (seat,)
                log((kind, seat))
            elif kind == "counter":
                s.counters += ((seat, move[1], move[2]),)
                log(("counter", seat, move[1], move[2]))
            else:
                log((kind, seat))
            s.responders = s.responders[1:]
            if not s.responders:
                if s.acceptors or s.counters:
                    s.phase = S.TRADE_CONFIRM
                else:
                    s.phase, s.offer = S.MAIN, None
        elif kind == "confirm":
            give, get = s.offer
            partner = move[1]
            for r in R5:
                s.hands[p][r] += get[r] - give[r]
                s.hands[partner][r] += give[r] - get[r]
            log(("trade", p, partner, give, get))
            s.offer, s.acceptors, s.counters, s.phase = None, (), (), S.MAIN
        elif kind == "take_counter":
            partner = move[1]
            _, give, get = next(c for c in s.counters if c[0] == partner)
            for r in R5:
                s.hands[p][r] += get[r] - give[r]
                s.hands[partner][r] += give[r] - get[r]
            log(("take_counter", p, partner))
            log(("trade", p, partner, give, get))
            s.offer, s.acceptors, s.counters, s.phase = None, (), (), S.MAIN
        elif kind == "cancel":
            log(("cancel", p))
            s.offer, s.acceptors, s.counters, s.phase = None, (), (), S.MAIN
        elif kind == "end":
            log(("end_turn", p))
            s.turn += 1
            s.turn_player = (p + 1) % s.settings.num_players
            s.phase = S.ROLL
            s.rolled = None
            s.dev_new = [0] * 5
            s.dev_played_turn = False
            s.offers_made = 0
            if s.settings.max_turns is not None and s.turn >= s.settings.max_turns:
                s.phase = S.OVER
                log(("game_over", None, "turn limit"))
                return s
            log(("turn", s.turn_player, s.turn))
        else:  # pragma: no cover - _check_legal rejects unknown moves
            raise IllegalMove(move, "unknown move")

        # A player wins only on their own turn, never during setup (RULES.md 11).
        if s.phase not in (S.SETUP_SETTLEMENT, S.SETUP_ROAD, S.OVER):
            tp = s.turn_player
            vp = total_vp(s, tp)
            if vp >= s.settings.vp_to_win:
                s.phase = S.OVER
                s.winner = tp
                log(("win", tp, vp, s.dev_hands[tp][VICTORY_POINT]))
        return s

    # ---- chat --------------------------------------------------------------------------

    def say(self, s: CatanState, seat: int, text: str, intent: tuple | None = None) -> CatanState:
        """A chat message from `seat`, at any time. Returns a new state whose only change is
        a public ("chat", seat, turn, turn_player, text, intent) event. `intent` is an optional
        structured reading of the message for bots (ARCHITECTURE 5.5)."""
        if not 0 <= seat < s.settings.num_players:
            raise IllegalMove(("say", seat), f"no seat {seat}")
        if not isinstance(text, str) or not text.strip():
            raise IllegalMove(("say", seat), "empty message")
        if len(text) > MAX_CHAT_LENGTH:
            raise IllegalMove(("say", seat), f"message longer than {MAX_CHAT_LENGTH} characters")
        new = self.copy(s)
        new.events.append(("chat", seat, s.turn, s.turn_player, text, intent))
        return new

    # ---- state changes -----------------------------------------------------------------

    @staticmethod
    def _pay(s: CatanState, seat: int, cost: Sequence[int]) -> None:
        for r in R5:
            s.hands[seat][r] -= cost[r]
            s.bank[r] += cost[r]

    @staticmethod
    def _gain(s: CatanState, seat: int, amounts: Sequence[int]) -> None:
        for r in R5:
            s.hands[seat][r] += amounts[r]
            s.bank[r] -= amounts[r]

    @staticmethod
    def _place_settlement(s: CatanState, seat: int, c: int) -> None:
        s.corner_owner[c] = seat
        s.corner_level[c] = S.SETTLEMENT
        s.settlements_left[seat] -= 1

    def _play_dev(self, s: CatanState, seat: int, card: int) -> None:
        s.dev_hands[seat][card] -= 1
        s.dev_played_turn = True
        s.events.append(("play_dev", seat, card))

    def _produce(self, s: CatanState, total: int) -> None:
        n = s.settings.num_players
        owed = [[0] * 5 for _ in range(n)]
        for h in s.board.number_hexes[total]:
            if h == s.robber:
                continue
            r = s.board.hex_terrain[h]
            for c in HEX_CORNERS[h]:
                owner = s.corner_owner[c]
                if owner != EMPTY:
                    owed[owner][r] += s.corner_level[c]  # settlement 1, city 2
        gains = [[0] * 5 for _ in range(n)]
        for r in R5:
            want = sum(owed[seat][r] for seat in range(n))
            if not want:
                continue
            if want <= s.bank[r]:
                for seat in range(n):
                    gains[seat][r] = owed[seat][r]
            else:  # bank shortage (RULES.md 5)
                claimants = [seat for seat in range(n) if owed[seat][r]]
                if len(claimants) == 1:
                    gains[claimants[0]][r] = s.bank[r]
                s.events.append(("shortage", r, tuple(owed[seat][r] for seat in range(n))))
        for seat in range(n):
            if any(gains[seat]):
                self._gain(s, seat, gains[seat])
                s.events.append(("gain", seat, tuple(gains[seat]), "roll"))

    def _update_longest_road(self, s: CatanState) -> None:
        """Recompute every player's road and move the award per RULES.md 10."""
        n = s.settings.num_players
        s.road_length = [longest_road_length(s.corner_owner, s.edge_owner, seat) for seat in range(n)]
        best = max(s.road_length)
        holder = s.longest_road
        leaders = [seat for seat in range(n) if s.road_length[seat] == best]
        if holder != EMPTY and s.road_length[holder] == best and best >= LONGEST_ROAD_MIN:
            return  # the holder is still (tied for) longest
        new = leaders[0] if best >= LONGEST_ROAD_MIN and len(leaders) == 1 else EMPTY
        if new != holder:
            s.longest_road = new
            s.events.append(("longest_road", None if new == EMPTY else new, best))

    # ---- copying and views -------------------------------------------------------------

    def copy(self, s: CatanState) -> CatanState:
        return CatanState(
            settings=s.settings,
            board=s.board,
            rng=s.rng.copy(),
            dice=s.dice.copy(),
            events=s.events.copy(),
            phase=s.phase,
            turn_player=s.turn_player,
            first_player=s.first_player,
            turn=s.turn,
            setup_order=s.setup_order,
            setup_step=s.setup_step,
            setup_corner=s.setup_corner,
            corner_owner=s.corner_owner[:],
            corner_level=s.corner_level[:],
            edge_owner=s.edge_owner[:],
            robber=s.robber,
            hands=[h[:] for h in s.hands],
            bank=s.bank[:],
            dev_hands=[h[:] for h in s.dev_hands],
            dev_new=s.dev_new[:],
            dev_deck=s.dev_deck[:],
            dev_played_turn=s.dev_played_turn,
            knights=s.knights[:],
            roads_left=s.roads_left[:],
            settlements_left=s.settlements_left[:],
            cities_left=s.cities_left[:],
            road_length=s.road_length[:],
            longest_road=s.longest_road,
            largest_army=s.largest_army,
            rolled=s.rolled,
            discard_left=s.discard_left[:],
            discard_floor=s.discard_floor[:],
            return_phase=s.return_phase,
            free_roads=s.free_roads,
            yop_left=s.yop_left,
            yop_floor=s.yop_floor,
            offers_made=s.offers_made,
            offer=s.offer,
            responders=s.responders,
            acceptors=s.acceptors,
            counters=s.counters,
            winner=s.winner,
        )

    def view_for(self, s: CatanState, seat: int) -> CatanView:
        n = s.settings.num_players
        hidden_bank = s.settings.hide_bank_cards
        own_dev = tuple(s.dev_hands[seat])
        # Deck plus opponents' hidden cards. Computed from hidden data, but it equals
        # 25 - played - own, which the viewer knows.
        unseen = tuple(s.dev_deck[c] + sum(s.dev_hands[o][c] for o in range(n) if o != seat) for c in range(5))
        return CatanView(
            seat=seat,
            settings=s.settings,
            board=s.board,
            phase=s.phase,
            current_player=self.current_player(s),
            turn_player=s.turn_player,
            first_player=s.first_player,
            turn=s.turn,
            setup_order=s.setup_order,
            setup_step=s.setup_step,
            setup_corner=s.setup_corner,
            corner_owner=tuple(s.corner_owner),
            corner_level=tuple(s.corner_level),
            edge_owner=tuple(s.edge_owner),
            robber=s.robber,
            own_hand=tuple(s.hands[seat]),
            own_dev=own_dev,
            own_dev_new=tuple(s.dev_new) if seat == s.turn_player else (0,) * 5,
            hand_sizes=tuple(sum(h) for h in s.hands),
            dev_counts=tuple(sum(h) for h in s.dev_hands),
            dev_new_count=sum(s.dev_new),
            unseen_dev=unseen,
            bank=None if hidden_bank else tuple(s.bank),
            dev_deck_size=None if hidden_bank else sum(s.dev_deck),
            dev_played_turn=s.dev_played_turn,
            knights=tuple(s.knights),
            roads_left=tuple(s.roads_left),
            settlements_left=tuple(s.settlements_left),
            cities_left=tuple(s.cities_left),
            road_length=tuple(s.road_length),
            longest_road=s.longest_road,
            largest_army=s.largest_army,
            public_vp=tuple(public_vp(s, p) for p in range(n)),
            own_vp=total_vp(s, seat),
            rolled=s.rolled,
            roll_odds=tuple(s.dice.probabilities(s.turn_player)),
            dice=RandomDice() if isinstance(s.dice, RandomDice) else s.dice.copy(),
            discard_left=tuple(s.discard_left),
            discard_floor=tuple(s.discard_floor),
            return_phase=s.return_phase,
            free_roads=s.free_roads,
            yop_left=s.yop_left,
            yop_floor=s.yop_floor,
            offers_made=s.offers_made,
            offer=s.offer,
            responders=s.responders,
            acceptors=s.acceptors,
            counters=s.counters,
            winner=s.winner,
            events=s.events.view(seat),
        )

    # ---- hidden information ------------------------------------------------------------

    def determinize(self, view: CatanView, rng: random.Random) -> CatanState:
        """A full state consistent with `view`: opponents' resource hands are sampled
        from the belief tracker, their development cards from the unseen pool."""
        from .belief import tracker_for  # local import: belief imports this module

        n = view.settings.num_players
        tracker = tracker_for(view)
        hands = [list(h) for h in tracker.sample(rng)]
        hands[view.seat] = list(view.own_hand)
        dev_hands = tracker.sample_dev_hands(rng)
        dev_hands[view.seat] = list(view.own_dev)
        deck = [view.unseen_dev[c] - sum(dev_hands[o][c] for o in range(n) if o != view.seat) for c in range(5)]
        if view.seat == view.turn_player:
            dev_new = list(view.own_dev_new)
        else:
            dev_new = [0] * 5
            cards = [c for c in range(5) for _ in range(dev_hands[view.turn_player][c])]
            rng.shuffle(cards)
            for c in cards[: view.dev_new_count]:
                dev_new[c] += 1
        dice = RandomDice() if isinstance(view.dice, RandomDice) else view.dice.copy()
        return CatanState(
            settings=view.settings,
            board=view.board,
            rng=Streams(rng.getrandbits(64)),
            dice=dice,
            events=EventLog.from_view(view.events, view.seat, n),
            phase=view.phase,
            turn_player=view.turn_player,
            first_player=view.first_player,
            turn=view.turn,
            setup_order=view.setup_order,
            setup_step=view.setup_step,
            setup_corner=view.setup_corner,
            corner_owner=list(view.corner_owner),
            corner_level=list(view.corner_level),
            edge_owner=list(view.edge_owner),
            robber=view.robber,
            hands=hands,
            bank=list(tracker.bank),
            dev_hands=dev_hands,
            dev_new=dev_new,
            dev_deck=deck,
            dev_played_turn=view.dev_played_turn,
            knights=list(view.knights),
            roads_left=list(view.roads_left),
            settlements_left=list(view.settlements_left),
            cities_left=list(view.cities_left),
            road_length=list(view.road_length),
            longest_road=view.longest_road,
            largest_army=view.largest_army,
            rolled=view.rolled,
            discard_left=list(view.discard_left),
            discard_floor=list(view.discard_floor),
            return_phase=view.return_phase,
            free_roads=view.free_roads,
            yop_left=view.yop_left,
            yop_floor=view.yop_floor,
            offers_made=view.offers_made,
            offer=view.offer,
            responders=view.responders,
            acceptors=view.acceptors,
            counters=view.counters,
            winner=view.winner,
        )
