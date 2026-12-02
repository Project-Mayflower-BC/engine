"""Catan passes the harness conformance suite (ARCHITECTURE 6, FR-04/FR-05).

Full random games are thousands of moves (most of them trade offers and
responses), so the suite runs on turn-capped games across several settings,
plus a few uncapped games for the basic checks.
"""

import json

import pytest

from mayflower_engine import GameSettings, RandomBot, get_game, play_game
from mayflower_engine.games.catan.jsonio import board_json, view_json
from mayflower_engine.games.catan.rules import (
    ACCEPT, BUY_DEV, CANCEL, END, KNIGHT_MOVE, REJECT, ROLL, YEAR_OF_PLENTY_MOVE, city, confirm, counter, discard,
    maritime, monopoly, offer, road, robber, settlement, take, take_counter,
)
from mayflower_engine.serialize import move_from_json, move_to_json
from mayflower_engine.testing import check_random_games, run_all

GAME = get_game("catan")

BAD_MOVES = [
    ROLL, END, BUY_DEV, KNIGHT_MOVE, YEAR_OF_PLENTY_MOVE, ACCEPT, REJECT, CANCEL, confirm(1), discard(0), take(0),
    monopoly(0), maritime(0, 1), city(0), settlement(0), road(0), robber(0, None), robber(3, 1),
    offer((1, 0, 0, 0, 0), (1, 0, 0, 0, 0)), offer((0, 0, 0, 0, 0), (0, 1, 0, 0, 0)), ("nonsense",),
    counter((1, 0, 0, 0, 0), (1, 0, 0, 0, 0)), counter((0, 0, 0, 0, 9), (0, 0, 0, 9, 0)), take_counter(1),
]


@pytest.mark.parametrize(
    "settings",
    [
        GameSettings(max_turns=40),
        GameSettings.one_v_one(max_turns=40),
        GameSettings.colonist_ranked(max_turns=30, hide_bank_cards=True),
        GameSettings(num_players=3, max_turns=30, max_trade_offers_per_turn=0, options={"board": "beginner"}),
    ],
    ids=["4p", "1v1-balanced-friendly", "ranked-hidden-bank", "3p-no-trades-beginner"],
)
def test_conformance(settings):
    run_all(GAME, settings, bad_moves=BAD_MOVES, n_games=2)


def test_full_games_finish():
    check_random_games(GAME, GameSettings(), n_games=2)


def test_moves_and_views_round_trip_through_json():
    r = play_game(GAME, [RandomBot() for _ in range(4)], GameSettings(max_turns=20), seed=4)
    for _, move in r.moves:
        assert move_from_json(json.loads(json.dumps(move_to_json(move)))) == move
    state = GAME.new_game(GameSettings(), 4)
    for _, move in r.moves[:200]:
        state = GAME.apply(state, move)
    data = view_json(GAME.view_for(state, 0), legal=GAME.legal_moves(state))
    json.dumps(data)
    assert all(e["text"] for e in data["events"])
    assert len(board_json(state.board)["hexes"]) == 19
