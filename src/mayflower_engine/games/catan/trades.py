"""Every possible player trade, and features a trade model scores them with.

Bots choose moves from `legal_moves`, which only lists a short menu of offers.
A trade model works differently: it scores *every* trade up to
MAX_CARDS_PER_SIDE cards a side in one batch and proposes or accepts the best.
`apply` accepts any of these trades, so whatever the model picks can be played.

- `PILES`: the 251 ways to hold 1-5 cards of 5 resources.
- `ALL_TRADES`: the 10,750 (give, get) pairs with no resource on both sides.
- `offer_candidates(view)` / `counter_candidates(view)`: the trades the viewer
  could make right now (it holds what it would give).
- `trade_features(view, give, get, partner)`: one fixed-length row per trade,
  with names in `TRADE_FEATURE_NAMES`. These are the hand-made signals people
  use (how many cards for how many, how rare each resource is on this board,
  what each side could build afterwards, who is leading), so the network
  doesn't have to discover them. Only what the viewer knows is used:
  opponents' hands come from the belief tracker.

Trades are always written from the proposer's side: `give` is what the
proposer hands over.
"""

from __future__ import annotations

from functools import lru_cache
from itertools import product
from typing import Sequence

from .belief import tracker_for
from .constants import CITY_COST, DEV_CARD_COST, RESOURCE_NAMES, ROAD_COST, SETTLEMENT_COST
from .rules import public_vp, trade_rates
from .topology import CORNER_HEXES, NUM_CORNERS

MAX_CARDS_PER_SIDE = 5
R5 = range(5)

PILES: tuple[tuple[int, ...], ...] = tuple(
    c for c in product(range(MAX_CARDS_PER_SIDE + 1), repeat=5) if 1 <= sum(c) <= MAX_CARDS_PER_SIDE
)
ALL_TRADES: tuple[tuple[tuple[int, ...], tuple[int, ...]], ...] = tuple(
    (g, r) for g in PILES for r in PILES if not any(a and b for a, b in zip(g, r))
)
_BUILDS = (("road", ROAD_COST), ("settlement", SETTLEMENT_COST), ("city", CITY_COST), ("dev_card", DEV_CARD_COST))


def _fits(hand: Sequence[int], pile: Sequence[int]) -> bool:
    return all(h >= p for h, p in zip(hand, pile))


@lru_cache(maxsize=4096)
def _trades_paying(hand: tuple[int, ...], side: int, max_cards: int) -> tuple:
    return tuple(t for t in ALL_TRADES
                 if sum(t[0]) <= max_cards and sum(t[1]) <= max_cards and _fits(hand, t[side]))


def offer_candidates(view, max_cards: int = MAX_CARDS_PER_SIDE) -> tuple:
    """Every (give, get) offer the viewer can afford, up to max_cards a side."""
    return _trades_paying(tuple(view.own_hand), 0, max_cards)


def counter_candidates(view, max_cards: int = MAX_CARDS_PER_SIDE) -> tuple:
    """Every counter the viewer (a responder) can afford. Written from the turn
    player's side like the rules' ("counter", give, get): the viewer pays `get`."""
    return _trades_paying(tuple(view.own_hand), 1, max_cards)


# ---- board signals ------------------------------------------------------------------


def _pips(n: int) -> int:
    return 6 - abs(7 - n) if n else 0


def board_production(view) -> tuple[float, ...]:
    """Expected cards of each resource per roll from the whole board, robber hex excluded.
    A low number means the resource is scarce on this board, so it trades at a premium."""
    prod = [0.0] * 5
    b = view.board
    for c in range(NUM_CORNERS):
        if view.corner_owner[c] < 0:
            continue
        for h in CORNER_HEXES[c]:
            if h != view.robber and b.hex_number[h] and b.hex_terrain[h] < 5:
                prod[b.hex_terrain[h]] += view.corner_level[c] * _pips(b.hex_number[h]) / 36
    return tuple(prod)


def board_supply(view) -> tuple[float, ...]:
    """Pips of each resource on the board, whether built on or not (robber hex excluded)."""
    sup = [0.0] * 5
    b = view.board
    for h in range(len(b.hex_terrain)):
        if h != view.robber and b.hex_terrain[h] < 5:
            sup[b.hex_terrain[h]] += _pips(b.hex_number[h])
    return tuple(sup)


def seat_production(view, seat: int) -> tuple[float, ...]:
    prod = [0.0] * 5
    b = view.board
    for c in range(NUM_CORNERS):
        if view.corner_owner[c] != seat:
            continue
        for h in CORNER_HEXES[c]:
            if h != view.robber and b.hex_number[h] and b.hex_terrain[h] < 5:
                prod[b.hex_terrain[h]] += view.corner_level[c] * _pips(b.hex_number[h]) / 36
    return tuple(prod)


def _builds(hand: Sequence[float]) -> list[float]:
    return [float(all(h >= c for h, c in zip(hand, cost))) for _, cost in _BUILDS]


# ---- features -----------------------------------------------------------------------

TRADE_FEATURE_NAMES: tuple[str, ...] = (
    *(f"give_{r}" for r in RESOURCE_NAMES),
    *(f"get_{r}" for r in RESOURCE_NAMES),
    "cards_given", "cards_received", "net_cards", "give_get_ratio",
    *(f"scarcity_{r}" for r in RESOURCE_NAMES),
    "scarcity_given", "scarcity_received",
    *(f"my_production_{r}" for r in RESOURCE_NAMES),
    "my_production_of_given", "my_production_of_received",
    *(f"partner_production_{r}" for r in RESOURCE_NAMES),
    *(f"i_can_build_{k}_before" for k, _ in _BUILDS),
    *(f"i_can_build_{k}_after" for k, _ in _BUILDS),
    *(f"partner_can_build_{k}_before" for k, _ in _BUILDS),
    *(f"partner_can_build_{k}_after" for k, _ in _BUILDS),
    "partner_can_pay",
    "my_public_vp", "partner_public_vp", "leader_public_vp", "partner_is_leader", "partner_vp_gap",
    "partner_hand_size", "my_hand_size_after",
    "my_bank_rate_given", "my_bank_rate_received",
    "bank_given", "bank_received",
)


def trade_features(view, give: Sequence[int], get: Sequence[int], partner: int | None = None,
                   tracker=None) -> list[float]:
    """One row of features for the viewer trading `give` for `get` with `partner`
    (None: an offer to the whole table, partner terms are averaged over opponents).
    Uses only what the viewer knows; opponents' hands come from the belief tracker."""
    tracker = tracker or tracker_for(view)
    me = view.seat
    n = view.settings.num_players
    opponents = [p for p in range(n) if p != me] if partner is None else [partner]
    supply = board_supply(view)
    average = (sum(supply) / 5) or 1.0
    scarcity = [1.0 - s / average for s in supply]  # 0 = typical, > 0 rarer than average, < 0 plentiful
    mine = seat_production(view, me)
    hand = view.own_hand
    after = [hand[r] - give[r] + get[r] for r in R5]
    cards_given, cards_received = sum(give), sum(get)

    partner_prod = [0.0] * 5
    p_before = [0.0] * 4
    p_after = [0.0] * 4
    can_pay = 0.0
    for p in opponents:
        prod = seat_production(view, p)
        partner_prod = [a + b / len(opponents) for a, b in zip(partner_prod, prod)]
        for hand_p, w in tracker.possible_hands(p).items():
            w /= len(opponents)
            if _fits(hand_p, get):
                can_pay += w
                after_p = [hand_p[r] + give[r] - get[r] for r in R5]
                p_after = [a + w * b for a, b in zip(p_after, _builds(after_p))]
            p_before = [a + w * b for a, b in zip(p_before, _builds(hand_p))]

    vps = [public_vp(view, p) for p in range(n)]
    leader = max(vps[p] for p in range(n) if p != me) if n > 1 else 0
    partner_vp = sum(vps[p] for p in opponents) / len(opponents)
    rates = trade_rates(view, me)
    bank = tracker.bank
    weight = lambda pile, vals: sum(pile[r] * vals[r] for r in R5) / max(1, sum(pile))  # noqa: E731

    row = [
        *(g / 5 for g in give), *(g / 5 for g in get),
        cards_given / 5, cards_received / 5, (cards_received - cards_given) / 5,
        cards_given / max(1, cards_received),
        *scarcity, weight(give, scarcity), weight(get, scarcity),
        *mine, weight(give, mine), weight(get, mine),
        *partner_prod,
        *_builds(hand), *_builds(after),
        *p_before, *p_after,
        can_pay,
        vps[me] / 10, partner_vp / 10, leader / 10,
        float(partner is not None and vps[partner] == leader and leader > 0),
        (partner_vp - vps[me]) / 10,
        sum(view.hand_sizes[p] for p in opponents) / len(opponents) / 10,
        sum(after) / 10,
        weight(give, [1 / x for x in rates]), weight(get, [1 / x for x in rates]),
        weight(give, [b / 19 for b in bank]), weight(get, [b / 19 for b in bank]),
    ]
    assert len(row) == len(TRADE_FEATURE_NAMES)
    return row


def trade_feature_rows(view, trades: Sequence, partner: int | None = None) -> list[list[float]]:
    """Feature rows for many trades at once (one tracker lookup)."""
    tracker = tracker_for(view)
    return [trade_features(view, g, r, partner, tracker) for g, r in trades]


# ---- negotiation history ---------------------------------------------------------------


def negotiations(events) -> list[dict]:
    """Every offer and counter in an event log, with each response and the outcome.
    The training data for "will they accept?" and "what do they counter with?".

    One dict per offer (a counter is its own entry, linked by `counter_to`):
        {"index": event index, "turn", "proposer", "give", "get", "counter_to",
         "responses": {seat: "accept" | "reject" | "counter"},
         "outcome": "traded" | "countered" (a counter was taken instead) | "cancelled" | "no_takers"
                    | "not_taken" (a counter the turn player passed on),
         "partner": seat or None}
    `give` is always what the proposer hands over."""
    out: list[dict] = []
    turn = 0
    current: dict | None = None
    counters: dict[int, dict] = {}

    def close(outcome: str, partner: int | None = None) -> None:
        nonlocal current
        taken = any(c.get("taken") for c in counters.values())
        if current is not None:
            if taken:
                current["outcome"], current["partner"] = "countered", None
            else:
                current["outcome"], current["partner"] = outcome, partner
        for seat, c in counters.items():
            c["outcome"] = "traded" if outcome == "traded" and partner == seat and c.get("taken") else "not_taken"
            c["partner"] = c["proposer_turn_player"] if c["outcome"] == "traded" else None
            c.pop("taken", None)
            c.pop("proposer_turn_player", None)
        counters.clear()
        current = None

    for i, e in enumerate(events):
        k = e[0]
        if k == "turn":
            turn = e[2]
        elif k == "offer":
            close("no_takers") if current is not None else None
            current = {"index": i, "turn": turn, "proposer": e[1], "give": e[2], "get": e[3], "counter_to": None,
                       "responses": {}, "outcome": None, "partner": None}
            out.append(current)
        elif k in ("accept", "reject") and current is not None:
            current["responses"][e[1]] = k
        elif k == "counter" and current is not None:
            current["responses"][e[1]] = "counter"
            # Stored from the counter's sender's side: they give what the turn player would get.
            c = {"index": i, "turn": turn, "proposer": e[1], "give": e[3], "get": e[2], "counter_to": current["index"],
                 "responses": {}, "outcome": None, "partner": None, "proposer_turn_player": current["proposer"]}
            counters[e[1]] = c
            out.append(c)
        elif k == "take_counter" and current is not None:
            counters[e[2]]["taken"] = True
            counters[e[2]]["responses"][e[1]] = "accept"
        elif k == "trade" and current is not None:
            close("traded", e[2])
        elif k == "cancel" and current is not None:
            close("cancelled")
        elif k in ("end_turn", "game_over") and current is not None:
            close("no_takers")
    for entry in out:
        if entry["outcome"] is None:
            entry["outcome"] = "no_takers"
    return out
