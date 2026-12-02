"""Trade candidates, trade features and negotiation history (games/catan/trades.py)."""

import random

import pytest

from mayflower_engine import GameSettings, IllegalMove, RandomBot, play_game
from mayflower_engine.games.catan import CatanGame
from mayflower_engine.games.catan import state as S
from mayflower_engine.games.catan.board import beginner_board
from mayflower_engine.games.catan.constants import BRICK, GRAIN, ORE, WOOL
from mayflower_engine.games.catan.rules import REJECT, counter, offer, one_hot, take_counter
from mayflower_engine.games.catan.trades import (
    ALL_TRADES, PILES, TRADE_FEATURE_NAMES, board_supply, counter_candidates, negotiations, offer_candidates, trade_features,
    trade_feature_rows,
)

GAME = CatanGame()


def main_phase(settings=None):
    s = GAME.new_game(settings or GameSettings(), 0, board=beginner_board(), first_player=0)
    s.phase, s.setup_step, s.rolled = S.MAIN, len(s.setup_order), (3, 4)
    return s


def test_every_trade_up_to_five_cards_a_side():
    assert len(PILES) == 251
    assert len(ALL_TRADES) == 10_750
    assert all(1 <= sum(g) <= 5 and 1 <= sum(r) <= 5 for g, r in ALL_TRADES)
    assert all(not (g[k] and r[k]) for g, r in ALL_TRADES for k in range(5))


def test_candidates_are_affordable_and_every_one_can_be_played():
    s = main_phase()
    s.hands[0] = [0, 0, 1, 2, 3]
    s.bank = [19, 19, 18, 17, 16]
    v = GAME.view_for(s, 0)
    cands = offer_candidates(v)
    assert cands and all(all(h >= g for h, g in zip(v.own_hand, give)) for give, _ in cands)
    assert all(sum(g) <= sum(v.own_hand) for g, _ in cands)
    for give, get in random.Random(0).sample(cands, 50):
        GAME.apply(s, offer(give, get))  # the rules accept anything the model can pick


def test_offers_are_capped_at_five_cards_a_side():
    s = main_phase()
    s.hands[0] = [0, 0, 0, 0, 6]
    GAME.apply(s, offer(one_hot(ORE, 5), one_hot(WOOL)))
    with pytest.raises(IllegalMove):
        GAME.apply(s, offer(one_hot(ORE, 6), one_hot(WOOL)))


def test_counter_candidates_are_what_the_responder_can_pay():
    s = main_phase()
    s.hands[0] = [0, 0, 0, 0, 1]
    s.hands[1] = [0, 0, 2, 0, 0]
    s = GAME.apply(s, offer(one_hot(ORE), one_hot(WOOL)))
    v = GAME.view_for(s, 1)
    cands = counter_candidates(v)
    assert cands and all(get[WOOL] == sum(get) and get[WOOL] <= 2 for _, get in cands)


def test_feature_rows_have_named_columns_and_track_card_ratio_and_scarcity():
    s = main_phase()
    s.hands[0] = [0, 0, 0, 3, 3]
    v = GAME.view_for(s, 0)
    row = dict(zip(TRADE_FEATURE_NAMES, trade_features(v, one_hot(ORE, 3), one_hot(BRICK))))
    assert len(trade_features(v, one_hot(ORE), one_hot(BRICK))) == len(TRADE_FEATURE_NAMES)
    assert row["cards_given"] == pytest.approx(0.6) and row["give_get_ratio"] == 3
    # Scarcity follows production pips, not hex counts. On the beginner board wool (2, 4, 5, 11:
    # 10 pips) is rarer than brick (6, 10, 5: 12 pips) even though it has more hexes.
    assert row["scarcity_wool"] > row["scarcity_brick"]
    supply = board_supply(v)
    order = sorted(range(5), key=lambda r: supply[r])
    names = ("brick", "lumber", "wool", "grain", "ore")
    assert [row[f"scarcity_{names[r]}"] for r in order] == sorted((row[f"scarcity_{n}"] for n in names), reverse=True)
    rows = trade_feature_rows(v, offer_candidates(v)[:20])
    assert len(rows) == 20 and all(len(r) == len(TRADE_FEATURE_NAMES) for r in rows)


def test_features_use_only_what_the_viewer_knows():
    s = main_phase()
    s.hands[1] = [0, 0, 5, 0, 0]
    v = GAME.view_for(s, 0)
    a = trade_features(v, one_hot(ORE), one_hot(WOOL), partner=1)
    s.hands[1] = [5, 0, 0, 0, 0]  # same count, different hidden cards
    s.hands[0] = [0, 0, 0, 0, 0]
    b = trade_features(GAME.view_for(s, 0), one_hot(ORE), one_hot(WOOL), partner=1)
    # The tracker for this hand-built position knows only counts, so hidden identities can't change the row.
    assert a == b


def test_negotiation_history_from_engine_events():
    s = main_phase()
    s.hands[0] = [0, 0, 0, 0, 2]
    s.hands[1] = [0, 0, 2, 0, 0]
    s.hands[2] = [0, 0, 1, 0, 0]
    s = GAME.apply(s, offer(one_hot(ORE), one_hot(WOOL)))
    s = GAME.apply(s, counter(one_hot(ORE, 2), one_hot(WOOL)))  # seat 1 wants 2 ore
    s = GAME.apply(s, ("accept",))  # seat 2 accepts the original
    s = GAME.apply(s, REJECT)
    s = GAME.apply(s, take_counter(1))  # seat 0 takes seat 1's counter instead
    log = negotiations(s.events.all())
    original, ctr = log
    assert original["proposer"] == 0 and original["give"] == one_hot(ORE) and original["outcome"] == "countered"
    assert original["responses"] == {1: "counter", 2: "accept", 3: "reject"}
    assert ctr["proposer"] == 1 and ctr["give"] == one_hot(WOOL) and ctr["get"] == one_hot(ORE, 2)
    assert ctr["outcome"] == "traded" and ctr["partner"] == 0 and ctr["counter_to"] == original["index"]


def test_negotiation_outcomes_in_self_play():
    r = play_game(GAME, [RandomBot() for _ in range(4)], GameSettings(max_turns=30), seed=3)
    s = GAME.new_game(GameSettings(max_turns=30), 3)
    for _, m in r.moves:
        s = GAME.apply(s, m)
    log = negotiations(s.events.all())
    trades = [e for e in s.events.all() if e[0] == "trade"]
    assert log and sum(e["outcome"] == "traded" for e in log) == len(trades)
    assert {e["outcome"] for e in log} <= {"traded", "countered", "cancelled", "no_takers", "not_taken"}
