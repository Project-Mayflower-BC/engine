"""The toy game is the harness's own test subject: if these pass, the
conformance checks, runner and bots work end to end."""

import random

import pytest

from mayflower_engine import BotError, FlatMonteCarloBot, GameSettings, IllegalMove, RandomBot, SettingsError, play_game
from mayflower_engine.bots.base import Bot
from mayflower_engine.games.toy import (
    ACCEPT, BUY, CANCEL, DRAW, END, GOLD, PLAY_GOLD, REJECT, ROLL, STAR, ToyGame, confirm, offer, play_thief,
)
from mayflower_engine.testing import check_chance, run_all

GAME = ToyGame()


@pytest.mark.parametrize(
    "settings",
    [GameSettings(), GameSettings(num_players=2, vp_to_win=15), GameSettings(num_players=6, vp_to_win=5, max_turns=40)],
    ids=["4p", "2p-15vp", "6p-turn-cap"],
)
def test_conformance(settings):
    bad = [ROLL, BUY, DRAW, PLAY_GOLD, END, ACCEPT, REJECT, CANCEL, confirm(0), confirm(1), offer(2, GOLD), offer(5, GOLD),
           play_thief(0), play_thief(99), ("nonsense",)]
    run_all(GAME, settings, bad_moves=bad)


def test_vp_target_from_settings():
    for vp in (3, 10, 15):
        r = play_game(GAME, [RandomBot() for _ in range(4)], GameSettings(vp_to_win=vp), seed=1)
        assert r.winner is not None
        assert r.returns[r.winner] == 1.0


def test_turn_cap_ends_without_winner():
    r = play_game(GAME, [RandomBot(), RandomBot()], GameSettings(num_players=2, vp_to_win=1000, max_turns=10), seed=0)
    assert r.winner is None and r.returns == [0.0, 0.0]


def test_unsupported_settings_rejected():
    with pytest.raises(SettingsError):
        GAME.new_game(GameSettings(num_players=7), 0)


def test_apply_rejects_with_reason():
    state = GAME.new_game(GameSettings(), 0)
    with pytest.raises(IllegalMove) as e:
        GAME.apply(state, END)
    assert e.value.reason


def test_runner_rejects_illegal_bot_move():
    class Cheater(Bot):
        name = "cheater"

        def choose_move(self, view, legal_moves, time_limit):
            return BUY

    with pytest.raises(BotError):
        play_game(GAME, [Cheater(), RandomBot()], GameSettings(num_players=2), seed=0)


def test_view_hides_opponent_hands():
    state = GAME.new_game(GameSettings(num_players=2), 0)
    state.hands[1] = [3, 2, 1]
    view = GAME.view_for(state, 0)
    assert view.hand_sizes[1] == 6
    assert not hasattr(view, "hands") and not hasattr(view, "deck")


def _to_main_phase(state):
    state = GAME.apply(state, ROLL)
    state.coins = [10] * len(state.coins)
    return state


def test_trade_flow_out_of_turn_responses():
    state = _to_main_phase(GAME.new_game(GameSettings(num_players=3), 0))
    state.hands = [[0, 0, 0], [0, 0, 1], [0, 0, 0]]
    state = GAME.apply(state, offer(2, STAR))
    # Responders are asked in seat order after the offerer; only a holder may accept.
    assert GAME.current_player(state) == 1 and ACCEPT in GAME.legal_moves(state)
    state = GAME.apply(state, ACCEPT)
    assert GAME.current_player(state) == 2 and GAME.legal_moves(state) == [REJECT]
    state = GAME.apply(state, REJECT)
    assert GAME.current_player(state) == 0 and GAME.legal_moves(state) == [confirm(1), CANCEL]
    state = GAME.apply(state, confirm(1))
    assert state.hands[0][STAR] == 1 and state.hands[1][STAR] == 0
    assert (state.coins[0], state.coins[1]) == (8, 12)
    assert GAME.view_for(state, 2).events[-1] == ("trade", 0, 1, 2, STAR)


def test_offer_limit_from_settings():
    state = _to_main_phase(GAME.new_game(GameSettings(num_players=2, max_trade_offers_per_turn=1), 0))
    state = GAME.apply(GAME.apply(state, offer(2, GOLD)), REJECT)
    assert not any(m[0] == "offer" for m in GAME.legal_moves(state))


def test_private_events_only_reach_their_seat():
    state = _to_main_phase(GAME.new_game(GameSettings(num_players=2), 0))
    state = GAME.apply(state, DRAW)
    mine, theirs = GAME.view_for(state, 0).events, GAME.view_for(state, 1).events
    assert mine[-1][0] == "drew" and theirs[-1] == ("draw", 0)
    assert not any(e[0] == "drew" for e in theirs)


def test_flat_mc_beats_random():
    settings = GameSettings(num_players=2, vp_to_win=4, max_trade_offers_per_turn=1)
    wins = 0
    games = 20
    for seed in range(games):
        mc_seat = seed % 2  # rotate seats to cancel first-player advantage
        bots = [RandomBot(), RandomBot()]
        bots[mc_seat] = FlatMonteCarloBot(GAME, rollouts_per_move=4)
        wins += play_game(GAME, bots, settings, seed).winner == mc_seat
    assert wins / games > 0.65


# ---- chance outcomes and the unseen pool ----


def test_toy_implements_chance_outcomes():
    assert check_chance(GAME, GameSettings(num_players=3), n_games=10)


def test_two_roll_lookahead_with_chance_children():
    """Expectimax over two rolls: the tree covers every outcome once and the expected coins are exact."""
    settings = GameSettings(num_players=2, max_trade_offers_per_turn=0)
    state = GAME.new_game(settings, 0)
    leaves = []
    for first, p1, after_first in GAME.chance_children(state, ROLL):
        after_end = GAME.apply_chance(after_first, END, None)  # seat 1's turn
        for second, p2, leaf in GAME.chance_children(after_end, ROLL):
            leaves.append((p1 * p2, leaf.coins[0], leaf.coins[1]))
    assert len(leaves) == 36
    assert sum(p for p, _, _ in leaves) == pytest.approx(1.0)
    assert sum(p * c0 for p, c0, _ in leaves) == pytest.approx(3.5)
    assert sum(p * c1 for p, _, c1 in leaves) == pytest.approx(3.5)


def test_draw_odds_follow_the_cards_left_and_sampling_agrees():
    state = _to_main_phase(GAME.new_game(GameSettings(num_players=2), 0))
    state.deck = [1, 0, 3]
    assert dict(GAME.chance_outcomes(state, DRAW)) == pytest.approx({GOLD: 0.25, STAR: 0.75})
    stars = 0
    for i in range(2000):
        trial = GAME.copy(state)
        trial.rng = random.Random(i)
        stars += GAME.apply(trial, DRAW).hands[0][STAR]
    assert stars / 2000 == pytest.approx(0.75, abs=0.03)
    with pytest.raises(IllegalMove):
        GAME.apply_chance(state, DRAW, 1)  # no thief left in the deck


def test_unseen_pool_is_deck_plus_other_hands():
    state = GAME.new_game(GameSettings(num_players=3), 0)
    state.hands = [[1, 0, 0], [2, 1, 0], [0, 0, 1]]
    state.deck = [7, 5, 3]
    state.played = [0, 0, 0]
    assert GAME.view_for(state, 0).unseen == (9, 6, 4)
    assert GAME.view_for(state, 1).unseen == (8, 5, 4)
    sample = GAME.determinize(GAME.view_for(state, 0), random.Random(1))
    assert [sum(h) for h in sample.hands] == [1, 3, 1] and sample.hands[0] == [1, 0, 0]
    assert [sample.deck[c] + sample.hands[1][c] + sample.hands[2][c] for c in range(3)] == [9, 6, 4]
