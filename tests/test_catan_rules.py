"""Rule tests against hand-built positions (docs/RULES.md section 13)."""

import random

import pytest

from mayflower_engine import GameSettings, IllegalMove, RandomBot, play_game
from mayflower_engine.games.catan import CatanGame
from mayflower_engine.games.catan import state as S
from mayflower_engine.games.catan.belief import build_tracker
from mayflower_engine.games.catan.board import beginner_board, has_adjacent_reds, random_board
from mayflower_engine.games.catan.constants import (
    BRICK, DESERT, GENERIC, GRAIN, KNIGHT, LUMBER, MONOPOLY, ORE, ROAD_BUILDING, VICTORY_POINT, WOOL, YEAR_OF_PLENTY,
)
from mayflower_engine.games.catan.rules import (
    BUY_DEV, CANCEL, END, KNIGHT_MOVE, REJECT, ROLL, YEAR_OF_PLENTY_MOVE, city, counter, discard,
    longest_road_length, maritime, monopoly, offer, one_hot, road, robber, settlement, take, take_counter,
)
from mayflower_engine.games.catan.topology import (
    CORNER_EDGES, CORNER_HEXES, CORNER_NEIGHBORS, EDGE_CORNERS, HEX_CORNERS, NUM_CORNERS, NUM_HEXES, edge_between,
)

GAME = CatanGame()
EMPTY = S.EMPTY


# ---- position helpers ---------------------------------------------------------------


def fresh(settings=None, first=0):
    return GAME.new_game(settings or GameSettings(), 0, board=beginner_board(), first_player=first)


def main_phase(settings=None):
    """Seat 0's action phase on the beginner board with nothing built."""
    s = fresh(settings)
    s.phase = S.MAIN
    s.setup_step = len(s.setup_order)
    s.rolled = (3, 4)
    return s


def put_settlement(s, seat, c, level=S.SETTLEMENT):
    s.corner_owner[c] = seat
    s.corner_level[c] = level
    s.settlements_left[seat] -= 1
    if level == S.CITY:
        s.settlements_left[seat] += 1
        s.cities_left[seat] -= 1


def put_road(s, seat, e):
    s.edge_owner[e] = seat
    s.roads_left[seat] -= 1


def give(s, seat, **cards):
    names = ("brick", "lumber", "wool", "grain", "ore")
    for name, n in cards.items():
        r = names.index(name)
        s.hands[seat][r] += n
        s.bank[r] -= n


def path(start, length, avoid=()):
    """Corners of a simple path of `length` edges starting at `start` (deterministic)."""
    corners = [start]
    while len(corners) <= length:
        options = [c for c in CORNER_NEIGHBORS[corners[-1]] if c not in corners and c not in avoid]
        corners.append(min(options))
    return corners


def edges_of(corners):
    return [edge_between(a, b) for a, b in zip(corners, corners[1:])]


def interior_corner():
    return next(c for c in range(NUM_CORNERS) if len(CORNER_HEXES[c]) == 3)


# ---- setup and board ----------------------------------------------------------------


def test_setup_order_is_snake_and_resources_come_from_second_settlement():
    s = fresh()
    assert s.setup_order == (0, 1, 2, 3, 3, 2, 1, 0)
    seats = []
    rng = random.Random(1)
    while s.phase in (S.SETUP_SETTLEMENT, S.SETUP_ROAD):
        if s.phase == S.SETUP_SETTLEMENT:
            seats.append(s.turn_player)
        s = GAME.apply(s, rng.choice(GAME.legal_moves(s)))
    assert seats == [0, 1, 2, 3, 3, 2, 1, 0]
    assert s.phase == S.ROLL and s.turn_player == 0
    # Each seat's starting cards are exactly the non-desert hexes of its second settlement.
    for seat in range(4):
        second = [e for e in s.events.all() if e[0] == "build" and e[1] == seat and e[2] == "settlement"][1][3]
        want = [0] * 5
        for h in CORNER_HEXES[second]:
            if s.board.hex_terrain[h] != DESERT:
                want[s.board.hex_terrain[h]] += 1
        assert s.hands[seat] == want


def test_setup_road_must_touch_the_settlement_just_placed():
    s = fresh()
    c = interior_corner()
    s = GAME.apply(s, settlement(c))
    assert sorted(m[1] for m in GAME.legal_moves(s)) == sorted(CORNER_EDGES[c])
    far = next(e for e in range(72) if c not in EDGE_CORNERS[e])
    with pytest.raises(IllegalMove):
        GAME.apply(s, road(far))


def test_distance_rule_counts_own_settlements():
    s = main_phase()
    a, b, c2 = path(interior_corner(), 2)
    put_settlement(s, 0, a)
    put_road(s, 0, edge_between(a, b))
    put_road(s, 0, edge_between(b, c2))
    give(s, 0, brick=1, lumber=1, wool=1, grain=1)
    corners = [m[1] for m in GAME.legal_moves(s) if m[0] == "settlement"]
    assert b not in corners  # next to our own settlement
    assert c2 in corners


@pytest.mark.parametrize("layout", ["spiral", "random"])
def test_no_red_numbers_touch_and_spiral_start_varies(layout):
    maps = set()
    for seed in range(200):
        b = random_board(seed, layout)
        assert not has_adjacent_reds(b.hex_number)
        maps.add(b.hex_number)
    assert len(maps) > 20
    assert not has_adjacent_reds(beginner_board().hex_number)


# ---- rolling and the robber ---------------------------------------------------------


def test_before_the_roll_only_roll_and_dev_cards():
    s = main_phase()
    s.phase = S.ROLL
    give(s, 0, brick=5, lumber=5, wool=5, grain=5, ore=5)
    s.dev_hands[0][KNIGHT] = 1
    assert GAME.legal_moves(s) == [ROLL, KNIGHT_MOVE]


@pytest.mark.parametrize("cards,limit,expected", [(8, 7, 4), (9, 7, 4), (7, 7, 0), (10, 9, 5), (9, 9, 0)])
def test_discard_half_rounded_down(cards, limit, expected):
    s = main_phase(GameSettings(discard_limit=limit))
    s.phase = S.ROLL
    give(s, 1, ore=cards)
    s.dev_hands[1][KNIGHT] = 5  # development cards don't count toward the limit
    s = GAME.apply_chance(s, ROLL, 7)
    assert s.discard_left[1] == expected
    assert s.phase == (S.DISCARD if expected else S.ROBBER)


def test_discards_one_card_at_a_time_in_resource_order_and_never_dead_end():
    s = main_phase()
    s.phase = S.ROLL
    give(s, 1, brick=1, ore=7)  # 8 cards: discard 4
    s = GAME.apply_chance(s, ROLL, 7)
    assert GAME.current_player(s) == 1
    assert GAME.legal_moves(s) == [discard(BRICK), discard(ORE)]
    s = GAME.apply(s, discard(ORE))
    assert GAME.legal_moves(s) == [discard(ORE)]  # no brick after ore
    for _ in range(3):
        s = GAME.apply(s, discard(ORE))
    assert s.phase == S.ROBBER and s.hands[1] == [1, 0, 0, 0, 3]


def test_robber_must_move_desert_is_legal_and_dev_cards_cant_be_stolen():
    s = main_phase()
    s.phase = S.ROBBER
    hexes = {m[1] for m in GAME.legal_moves(s)}
    assert s.robber not in hexes and len(hexes) == NUM_HEXES - 1
    s.robber = 0
    assert s.board.desert in {m[1] for m in GAME.legal_moves(s)}
    c = HEX_CORNERS[5][0]
    put_settlement(s, 1, c)
    give(s, 1, wool=2)
    s.dev_hands[1][KNIGHT] = 3
    moves = [m for m in GAME.legal_moves(s) if m[1] == 5]
    assert moves == [robber(5, 1)]
    assert GAME.chance_outcomes(s, robber(5, 1)) == ((WOOL, 1.0),)


def test_victim_without_cards_is_never_offered():
    s = main_phase()
    s.phase = S.ROBBER
    put_settlement(s, 1, HEX_CORNERS[5][0])
    assert [m for m in GAME.legal_moves(s) if m[1] == 5] == [robber(5, None)]


def test_knight_moves_robber_without_discards():
    s = main_phase()
    s.phase = S.ROLL
    s.dev_hands[0][KNIGHT] = 1
    give(s, 1, ore=10)
    s = GAME.apply(s, KNIGHT_MOVE)
    assert s.phase == S.ROBBER and not any(s.discard_left)
    s = GAME.apply(s, GAME.legal_moves(s)[0])
    assert s.phase == S.ROLL  # a knight before the roll returns to the roll


def test_friendly_robber_blocks_hexes_of_players_with_few_public_points():
    settings = GameSettings(friendly_robber=True, friendly_robber_vp=2)
    s = main_phase(settings)
    s.phase = S.ROBBER
    protected_corner = HEX_CORNERS[5][0]
    put_settlement(s, 1, protected_corner)
    put_settlement(s, 1, HEX_CORNERS[15][3])
    s.dev_hands[1][VICTORY_POINT] = 3  # hidden VP cards don't count: still protected
    blocked = set(CORNER_HEXES[protected_corner]) | set(CORNER_HEXES[HEX_CORNERS[15][3]])
    hexes = {m[1] for m in GAME.legal_moves(s)}
    assert not hexes & blocked
    # With a third public point the player is no longer protected.
    put_settlement(s, 1, HEX_CORNERS[9][0])
    hexes = {m[1] for m in GAME.legal_moves(s)}
    assert set(CORNER_HEXES[protected_corner]) - {s.robber} <= hexes


def test_friendly_robber_applies_to_knights_too():
    s = main_phase(GameSettings(friendly_robber=True))
    s.dev_hands[0][KNIGHT] = 1
    put_settlement(s, 1, HEX_CORNERS[5][0])
    s = GAME.apply(s, KNIGHT_MOVE)
    assert not {m[1] for m in GAME.legal_moves(s)} & set(CORNER_HEXES[HEX_CORNERS[5][0]])


# ---- production and the bank ---------------------------------------------------------


def _hex_with_number(board, n):
    return next(h for h in range(NUM_HEXES) if board.hex_number[h] == n)


def test_robber_hex_does_not_produce():
    s = main_phase()
    s.phase = S.ROLL
    h = _hex_with_number(s.board, 6)
    put_settlement(s, 1, HEX_CORNERS[h][0])
    s.robber = h
    s2 = GAME.apply_chance(s, ROLL, 6)
    assert sum(s2.hands[1]) == sum(s.hands[1])
    s.robber = s.board.desert
    s2 = GAME.apply_chance(s, ROLL, 6)
    assert s2.hands[1][s.board.hex_terrain[h]] == 1


def test_bank_shortage():
    s = main_phase()
    s.phase = S.ROLL
    h = _hex_with_number(s.board, 10)
    r = s.board.hex_terrain[h]
    put_settlement(s, 1, HEX_CORNERS[h][0], S.CITY)
    put_settlement(s, 2, HEX_CORNERS[h][3])
    s.bank[r] = 2  # 3 owed, 2 left: two players owed, nobody gets any
    s2 = GAME.apply_chance(s, ROLL, 10)
    assert s2.hands[1][r] == 0 and s2.hands[2][r] == 0 and s2.bank[r] == 2
    s.corner_owner[HEX_CORNERS[h][3]] = EMPTY  # only one player owed: they get what's left
    s2 = GAME.apply_chance(s, ROLL, 10)
    assert s2.hands[1][r] == 2 and s2.bank[r] == 0


# ---- building and trading ------------------------------------------------------------


def test_road_cannot_continue_past_an_opponent_settlement():
    s = main_phase()
    a, b, c = path(interior_corner(), 2)
    put_settlement(s, 0, a)
    put_road(s, 0, edge_between(a, b))
    put_settlement(s, 1, b)
    give(s, 0, brick=1, lumber=1)
    roads = {m[1] for m in GAME.legal_moves(s) if m[0] == "road"}
    assert edge_between(b, c) not in roads
    assert all(a in EDGE_CORNERS[e] for e in roads)


def test_piece_limits():
    s = main_phase()
    give(s, 0, brick=5, lumber=5, wool=5, grain=5, ore=5)
    a, b, c = path(interior_corner(), 2)
    put_road(s, 0, edge_between(a, b))
    put_road(s, 0, edge_between(b, c))
    s.settlements_left[0] = 0
    assert not any(m[0] == "settlement" for m in GAME.legal_moves(s))
    put_settlement(s, 0, a)
    s.settlements_left[0] = 0
    s = GAME.apply(s, city(a))  # a city frees a settlement
    assert s.settlements_left[0] == 1
    assert settlement(c) in GAME.legal_moves(s)
    s.roads_left[0] = 0
    assert not any(m[0] == "road" for m in GAME.legal_moves(s))


def test_trade_offers_follow_the_rules():
    s = main_phase()
    give(s, 0, ore=3, grain=1)
    with pytest.raises(IllegalMove):  # like-for-like
        GAME.apply(s, offer(one_hot(ORE), one_hot(ORE)))
    with pytest.raises(IllegalMove):  # gift
        GAME.apply(s, offer(one_hot(ORE), (0, 0, 0, 0, 0)))
    with pytest.raises(IllegalMove):  # more than it holds
        GAME.apply(s, offer(one_hot(ORE, 4), one_hot(WOOL)))
    # The menu only has single-type offers, but a mixed human trade is accepted.
    mixed = offer((0, 0, 0, 1, 2), (0, 1, 0, 0, 0))
    assert mixed not in GAME.legal_moves(s)
    s = GAME.apply(s, mixed)
    assert s.phase == S.TRADE_RESPOND and GAME.current_player(s) == 1
    assert GAME.legal_moves(s) == [("reject",)]  # seat 1 can't pay
    give(s, 2, lumber=1)
    s = GAME.apply(s, ("reject",))
    assert GAME.legal_moves(s)[:2] == [("accept",), ("reject",)]
    s = GAME.apply(s, ("accept",))
    s = GAME.apply(s, ("reject",))
    assert GAME.legal_moves(s) == [("confirm", 2), ("cancel",)]
    s = GAME.apply(s, ("confirm", 2))
    assert s.hands[0] == [0, 1, 0, 0, 1] and s.hands[2] == [0, 0, 0, 1, 2]


def test_counter_offers():
    s = main_phase()
    give(s, 0, ore=2)
    give(s, 1, wool=2)
    s = GAME.apply(s, offer(one_hot(ORE), one_hot(WOOL)))  # seat 0: 1 ore for 1 wool
    want_two = counter(one_hot(ORE, 2), one_hot(WOOL))  # seat 1: "make it 2 ore"
    assert want_two in GAME.legal_moves(s)
    assert counter(one_hot(ORE), one_hot(GRAIN)) not in GAME.legal_moves(s)  # seat 1 has no grain to hand over
    s = GAME.apply(s, want_two)
    s = GAME.apply(s, REJECT)
    greedy = counter(one_hot(ORE, 3), one_hot(BRICK))  # seat 3 holds no brick: can't counter with it
    with pytest.raises(IllegalMove):
        GAME.apply(s, greedy)
    s = GAME.apply(s, REJECT)
    assert GAME.legal_moves(s) == [take_counter(1), CANCEL]
    s = GAME.apply(s, take_counter(1))
    assert s.hands[0][ORE] == 0 and s.hands[0][WOOL] == 1
    assert s.hands[1][ORE] == 2 and s.hands[1][WOOL] == 1
    assert s.phase == S.MAIN and s.counters == ()
    assert [e[0] for e in s.events.all()[-2:]] == ["take_counter", "trade"]


def test_counter_the_turn_player_cant_pay_is_not_takeable_and_counters_can_be_off():
    s = main_phase()
    give(s, 0, ore=1)
    give(s, 1, wool=1)
    s = GAME.apply(s, offer(one_hot(ORE), one_hot(WOOL)))
    s = GAME.apply(s, counter(one_hot(ORE, 2), one_hot(WOOL)))  # needs 2 ore; seat 0 has 1
    s = GAME.apply(s, REJECT)
    s = GAME.apply(s, REJECT)
    assert GAME.legal_moves(s) == [CANCEL]
    off = main_phase(GameSettings(options={"counter_offers": False}))
    give(off, 0, ore=1)
    give(off, 1, wool=1)
    off = GAME.apply(off, offer(one_hot(ORE), one_hot(WOOL)))
    assert not any(m[0] == "counter" for m in GAME.legal_moves(off))
    with pytest.raises(IllegalMove):
        GAME.apply(off, counter(one_hot(ORE, 2), one_hot(WOOL)))


def test_mixed_counter_is_accepted_even_though_bots_arent_offered_it():
    s = main_phase()
    give(s, 0, ore=1, grain=1)
    give(s, 1, wool=2)
    s = GAME.apply(s, offer(one_hot(ORE), one_hot(WOOL)))
    mixed = counter((0, 0, 0, 1, 1), (0, 0, 2, 0, 0))
    assert mixed not in GAME.legal_moves(s)
    s = GAME.apply(s, mixed)
    s = GAME.apply(s, REJECT)
    s = GAME.apply(s, REJECT)
    s = GAME.apply(s, take_counter(1))
    assert s.hands[0] == [0, 0, 2, 0, 0]


def test_chat_is_a_public_event_with_speaker_and_turn():
    s = main_phase()
    legal = GAME.legal_moves(s)
    before = len(s.events)
    s2 = GAME.say(s, 2, "anyone have wheat?")
    assert len(s.events) == before  # the input state is unchanged
    assert GAME.legal_moves(s2) == legal and s2.phase == s.phase and GAME.current_player(s2) == 0
    for seat in range(4):
        assert GAME.view_for(s2, seat).events[-1] == ("chat", 2, s.turn, s.turn_player, "anyone have wheat?", None)
    for bad in ((7, "hi"), (0, "   "), (0, "x" * 501)):
        with pytest.raises(IllegalMove):
            GAME.say(s, *bad)


def test_trading_needs_the_roll_and_offers_are_capped():
    s = main_phase(GameSettings(max_trade_offers_per_turn=1))
    give(s, 0, ore=2)
    s.phase = S.ROLL
    with pytest.raises(IllegalMove):
        GAME.apply(s, offer(one_hot(ORE), one_hot(WOOL)))
    s.phase = S.MAIN
    s = GAME.apply(s, offer(one_hot(ORE), one_hot(WOOL)))
    for _ in range(3):
        s = GAME.apply(s, ("reject",))
    assert not any(m[0] == "offer" for m in GAME.legal_moves(s))


def test_two_to_one_harbor_applies_only_to_its_resource():
    s = main_phase()
    edge, kind = next((e, k) for e, k in s.board.ports if k != GENERIC)
    put_settlement(s, 0, EDGE_CORNERS[edge][0])
    other = (kind + 1) % 5
    give(s, 0, **{("brick", "lumber", "wool", "grain", "ore")[kind]: 2, ("brick", "lumber", "wool", "grain", "ore")[other]: 3})
    moves = GAME.legal_moves(s)
    assert maritime(kind, other) in moves
    assert not any(m[0] == "maritime" and m[1] == other for m in moves)
    s = GAME.apply(s, maritime(kind, other))
    assert s.hands[0][kind] == 0 and s.hands[0][other] == 4


# ---- development cards ----------------------------------------------------------------


def test_one_dev_card_per_turn_never_one_bought_this_turn():
    s = main_phase()
    give(s, 0, wool=1, grain=1, ore=1)
    s = GAME.apply_chance(s, BUY_DEV, KNIGHT)
    assert KNIGHT_MOVE not in GAME.legal_moves(s)
    s.dev_hands[0][MONOPOLY] = 1
    s = GAME.apply(s, monopoly(ORE))
    s.dev_hands[0][YEAR_OF_PLENTY] = 1
    assert YEAR_OF_PLENTY_MOVE not in GAME.legal_moves(s)
    s = GAME.apply(s, END)
    for seat in (1, 2, 3):
        s.turn_player = seat
    s.turn_player = 0
    assert KNIGHT_MOVE in GAME.legal_moves(s)


def test_vp_card_bought_this_turn_counts_for_the_win():
    s = main_phase(GameSettings(vp_to_win=3))
    for c in path(interior_corner(), 2)[::2]:
        put_settlement(s, 0, c)
    give(s, 0, wool=1, grain=1, ore=1)
    s = GAME.apply_chance(s, BUY_DEV, VICTORY_POINT)
    assert s.phase == S.OVER and s.winner == 0


def test_year_of_plenty_with_a_short_bank_and_monopoly_with_none():
    s = main_phase()
    s.bank = [0, 0, 0, 0, 1]
    s.dev_hands[0][YEAR_OF_PLENTY] = 1
    s = GAME.apply(s, YEAR_OF_PLENTY_MOVE)
    assert GAME.legal_moves(s) == [take(ORE)]
    s = GAME.apply(s, take(ORE))
    assert s.phase == S.MAIN and s.hands[0][ORE] == 1
    s = main_phase()
    s.dev_hands[0][MONOPOLY] = 1
    s = GAME.apply(s, monopoly(BRICK))
    assert s.hands == [[0] * 5] * 4


def test_road_building_places_two_free_roads_or_as_many_as_possible():
    s = main_phase()
    a = interior_corner()
    put_settlement(s, 0, a)
    s.dev_hands[0][ROAD_BUILDING] = 1
    s = GAME.apply(s, ("road_building",))
    s = GAME.apply(s, road(CORNER_EDGES[a][0]))
    assert s.phase == S.ROAD_BUILDING
    s = GAME.apply(s, road(CORNER_EDGES[a][1]))
    assert s.phase == S.MAIN and s.hands[0] == [0] * 5 and s.roads_left[0] == 13
    s = main_phase()
    put_settlement(s, 0, a)
    s.roads_left[0] = 1
    s.dev_hands[0][ROAD_BUILDING] = 1
    s = GAME.apply(s, ("road_building",))
    s = GAME.apply(s, road(CORNER_EDGES[a][0]))
    assert s.phase == S.MAIN


# ---- awards and winning ---------------------------------------------------------------


def _loop_with_tail():
    h = 9  # centre hex
    ring = list(HEX_CORNERS[h])
    loop = [edge_between(ring[i], ring[(i + 1) % 6]) for i in range(6)]
    start = ring[0]
    out = next(c for c in CORNER_NEIGHBORS[start] if c not in ring)
    return ring, loop, edge_between(start, out), start


def test_longest_road_is_a_trail_loop_with_tail_counts_7():
    s = main_phase()
    ring, loop, tail, _ = _loop_with_tail()
    for e in loop + [tail]:
        put_road(s, 0, e)
    assert longest_road_length(s.corner_owner, s.edge_owner, 0) == 7


def test_longest_road_cannot_pass_through_an_enemy_building():
    s = main_phase()
    ring, loop, tail, start = _loop_with_tail()
    for e in loop + [tail]:
        put_road(s, 0, e)
    put_settlement(s, 1, start)  # both ends of the loop and the tail meet here
    assert longest_road_length(s.corner_owner, s.edge_owner, 0) == 6
    s.corner_owner[start] = 0  # our own building doesn't break it
    assert longest_road_length(s.corner_owner, s.edge_owner, 0) == 7


def _road_of(s, seat, corners):
    for e in edges_of(corners):
        put_road(s, seat, e)


def test_longest_road_award_rules():
    s = main_phase()
    top = path(0, 6)  # 6 roads for seat 0
    _road_of(s, 0, top)
    GAME._update_longest_road(s)
    assert s.longest_road == 0 and s.road_length[0] == 6
    bottom = path(53, 6, avoid=top)  # seat 1 ties at 6: holder keeps it
    _road_of(s, 1, bottom)
    GAME._update_longest_road(s)
    assert s.longest_road == 0
    # A building in the middle of seat 0's road: seat 1 is now strictly longest.
    s.corner_owner[top[3]] = 2
    GAME._update_longest_road(s)
    assert s.longest_road == 1
    # Break seat 1 too, leaving nobody with 5 or more: the card is set aside.
    s.corner_owner[bottom[3]] = 2
    GAME._update_longest_road(s)
    assert s.longest_road == EMPTY


def test_settlement_built_into_a_road_breaks_it_and_moves_the_award():
    """An opponent's settlement in the middle of the holder's road splits it (RULES.md 10)."""
    for start in range(NUM_CORNERS):
        corners = path(start, 6)
        x = corners[3]
        spare = [e for e in CORNER_EDGES[x] if e not in edges_of(corners)]
        if spare:
            break
    s = main_phase()
    s.turn_player = 0
    _road_of(s, 1, corners)  # seat 1: 6 roads, holds Longest Road
    put_settlement(s, 1, corners[0])
    b = path(53, 5, avoid=corners + list(EDGE_CORNERS[spare[0]]))
    _road_of(s, 2, b)  # seat 2: 5 roads
    GAME._update_longest_road(s)
    assert s.longest_road == 1
    put_road(s, 0, spare[0])  # seat 0 reaches the middle of seat 1's road
    give(s, 0, brick=1, lumber=1, wool=1, grain=1)
    s = GAME.apply(s, settlement(x))
    assert s.road_length[1] == 3  # split into 3 + 3
    assert s.longest_road == 2  # seat 2 is now strictly longest with 5
    assert any(e[0] == "longest_road" and e[1] == 2 for e in s.events.all())


def test_longest_road_set_aside_when_others_tie():
    s = main_phase()
    a = path(0, 7)
    _road_of(s, 0, a)
    b = path(53, 5, avoid=a)
    _road_of(s, 1, b)
    GAME._update_longest_road(s)
    assert s.longest_road == 0
    middle = [c for c in range(NUM_CORNERS) if c not in a and c not in b]
    c3 = path(next(c for c in middle if all(n in middle for n in CORNER_NEIGHBORS[c])), 5, avoid=a + b)
    _road_of(s, 2, c3)
    s.corner_owner[a[3]] = 3  # seat 0 drops to 3 + 4; seats 1 and 2 tie at 5
    GAME._update_longest_road(s)
    assert s.road_length[1] == s.road_length[2] == 5 and s.longest_road == EMPTY


def test_largest_army_moves_only_on_strictly_more_knights():
    s = main_phase()
    s.knights = [0, 3, 0, 0]
    s.largest_army = 1
    s.knights[0] = 2
    s.dev_hands[0][KNIGHT] = 1
    s2 = GAME.apply(s, KNIGHT_MOVE)  # 3 knights: a tie, no transfer
    assert s2.largest_army == 1
    s.knights[0] = 3
    s2 = GAME.apply(s, KNIGHT_MOVE)
    assert s2.largest_army == 0


def test_win_reached_on_someone_elses_turn_waits_for_your_turn():
    s = main_phase()
    for c in path(interior_corner(), 8)[::2]:
        put_settlement(s, 1, c)
    s.dev_hands[1][VICTORY_POINT] = 5  # seat 1 has 10 points during seat 0's turn
    give(s, 0, ore=1)
    s = GAME.apply(s, offer(one_hot(ORE), one_hot(WOOL)))
    assert s.phase != S.OVER
    for _ in range(3):
        s = GAME.apply(s, ("reject",))
    s = GAME.apply(s, END)
    assert s.phase == S.OVER and s.winner == 1


# ---- hidden information -----------------------------------------------------------------


def test_views_hide_opponents_cards():
    s = main_phase(GameSettings(hide_bank_cards=True))
    give(s, 1, ore=2)
    s.dev_hands[1][KNIGHT] = 1
    v = GAME.view_for(s, 0)
    assert v.own_hand == (0,) * 5 and v.hand_sizes[1] == 2 and v.dev_counts[1] == 1
    assert v.bank is None and v.dev_deck_size is None
    assert not hasattr(v, "hands")


@pytest.mark.parametrize("seed", range(6))
def test_true_hand_is_always_possible(seed):
    """In self-play, every seat's tracker always includes the real hands (ARCHITECTURE 5.1)."""
    settings = GameSettings(max_turns=60)
    s = GAME.new_game(settings, seed)
    rng = random.Random(seed)
    trackers = None
    step = 0
    while not GAME.is_terminal(s):
        s = GAME.apply(s, rng.choice(GAME.legal_moves(s)))
        step += 1
        if step % 25 and not GAME.is_terminal(s):
            continue
        for seat in range(4):
            t = build_tracker(GAME.view_for(s, seat))
            for other in range(4):
                assert tuple(s.hands[other]) in t.possible_hands(other)
            assert t.bank == s.bank
            assert t.dev.unseen() == GAME.view_for(s, seat).unseen_dev


def test_steal_outcome_frequencies_match_the_victims_hand():
    s = main_phase()
    s.phase = S.ROBBER
    put_settlement(s, 1, HEX_CORNERS[5][0])
    give(s, 1, wool=3, ore=1)
    counts = {WOOL: 0, ORE: 0}
    for i in range(2000):
        s.rng.steal.seed(i)
        counts[GAME.apply(s, robber(5, 1)).hands[0].index(1)] += 1
    assert 0.70 < counts[WOOL] / 2000 < 0.80


def test_random_games_finish_with_a_winner():
    for seed in range(5):
        r = play_game(GAME, [RandomBot() for _ in range(4)], GameSettings(), seed)
        assert r.winner is not None
