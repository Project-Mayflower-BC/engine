import random

import pytest

from mayflower_engine.games.catan.devcards import (
    DEV_DECK, KNIGHT, MONOPOLY, VICTORY_POINT, DevCardTracker,
)


def test_unseen_pool_is_deck_plus_opponents_hidden_cards():
    t = DevCardTracker(4, viewer=0)
    t.bought(0, 1, KNIGHT)
    t.bought(1, 1)
    t.bought(1, 2)
    t.played(1, MONOPOLY, 3)
    assert t.unseen() == (13, 5, 2, 2, 1)
    assert t.deck_left() == 22
    assert t.hidden_count(1) == 1 and t.card_ages(1, 5) == (3,)  # the oldest card was the one played


def test_prior_knight_odds_are_hypergeometric():
    t = DevCardTracker(2, viewer=0)
    t.bought(1, 1)
    t.bought(1, 2)
    # 25 unseen, 11 non-knights: P(no knight in 2) = 11/25 * 10/24
    assert t.p_knight(1) == pytest.approx(1 - 11 / 25 * 10 / 24)
    assert sum(t.expected_hand(1)) == pytest.approx(2)
    assert t.expected_hand(1)[KNIGHT] == pytest.approx(2 * 14 / 25)


def test_passing_under_the_robber_lowers_knight_odds_and_raises_vp_odds():
    t = DevCardTracker(2, viewer=0)
    t.bought(1, 1)
    before = t.p_knight(1), t.expected_hand(1)[VICTORY_POINT]
    for turn in (3, 5, 7):
        t.turn_ended(1, turn, robber_on_seat=True)
    assert t.pass_count(1) == 3
    after = t.p_knight(1), t.expected_hand(1)[VICTORY_POINT]
    assert after[0] < before[0] and after[1] > before[1]
    assert sum(t.expected_hand(1)) == pytest.approx(1)
    # 0.2^3 likelihood ratio on "knight": 14*0.008 / (14*0.008 + 11)
    assert t.p_knight(1) == pytest.approx(14 * 0.008 / (14 * 0.008 + 11))


def test_what_does_not_count_as_a_pass():
    t = DevCardTracker(2, viewer=0)
    t.bought(1, 4)
    t.turn_ended(1, 4, robber_on_seat=True)  # bought this turn: can't play it yet
    t.turn_ended(1, 6, robber_on_seat=False)  # robber elsewhere
    t.bought(1, 6)
    t.played(1, MONOPOLY, 8)
    t.turn_ended(1, 8, robber_on_seat=True)  # played another card: one per turn
    t.turn_ended(0, 8, robber_on_seat=True)  # the viewer knows its own cards
    assert t.pass_count(1) == 0 and t.pass_count(0) == 0


def test_cards_bought_after_a_pass_are_not_affected_by_it():
    old_only = DevCardTracker(2, viewer=0)
    old_only.bought(1, 1)
    old_only.turn_ended(1, 3, robber_on_seat=True)
    old_only.bought(1, 4)

    both_old = DevCardTracker(2, viewer=0)
    both_old.bought(1, 1)
    both_old.bought(1, 2)
    both_old.turn_ended(1, 3, robber_on_seat=True)
    assert old_only.p_knight(1) > both_old.p_knight(1)


def _simulated_p_knight(buy_turns, passes, unseen, rate, n=200_000, seed=0):
    """Rejection sampling: deal hidden cards in buy order, keep a sample through each pass with
    probability (1 - rate*pressure) if a Knight was playable then."""
    rng = random.Random(seed)
    pool = [c for c, k in enumerate(unseen) for _ in range(k)]
    kept = knights = 0
    for _ in range(n):
        hand = rng.sample(pool, len(buy_turns))
        ok = True
        for turn, pressure in passes:
            if any(c == KNIGHT for c, b in zip(hand, buy_turns) if b < turn) and rng.random() < rate * pressure:
                ok = False
                break
        if ok:
            kept += 1
            knights += KNIGHT in hand
    return knights / kept


def test_knight_odds_match_simulation():
    t = DevCardTracker(3, viewer=0, knight_play_rate=0.7)
    t.bought(0, 1, VICTORY_POINT)
    for turn in (2, 3, 6):
        t.bought(1, turn)
    t.bought(2, 2)
    t.turn_ended(1, 4, robber_on_seat=True, pressure=1.0)
    t.turn_ended(1, 7, robber_on_seat=True, pressure=0.5)
    want = _simulated_p_knight([2, 3, 6], [(4, 1.0), (7, 0.5)], t.unseen(), 0.7)
    assert t.p_knight(1) == pytest.approx(want, abs=0.006)


def test_sampled_hands_are_consistent_and_follow_the_posterior():
    t = DevCardTracker(3, viewer=0)
    t.bought(0, 1, KNIGHT)
    t.bought(1, 1)
    t.bought(1, 2)
    t.bought(2, 1)
    t.turn_ended(1, 5, robber_on_seat=True)
    rng = random.Random(3)
    unseen = t.unseen()
    n, with_knight = 4000, 0
    for _ in range(n):
        hands = t.sample_hands(rng)
        assert sorted(hands) == [1, 2]
        assert sum(hands[1]) == 2 and sum(hands[2]) == 1
        assert all(hands[1][c] + hands[2][c] <= unseen[c] for c in range(5))
        with_knight += hands[1][KNIGHT] > 0
    assert with_knight / n == pytest.approx(t.p_knight(1), abs=0.03)


def test_own_draw_odds_shift_toward_knights_when_opponents_seem_to_lack_them():
    t = DevCardTracker(2, viewer=0)
    for turn in range(1, 6):
        t.bought(1, turn)
    plain = t.own_draw_odds()
    assert sum(plain) == pytest.approx(1) and plain[KNIGHT] == pytest.approx(14 / 25)
    for turn in range(7, 12, 2):
        t.turn_ended(1, turn, robber_on_seat=True)
    assert t.own_draw_odds()[KNIGHT] > plain[KNIGHT]


def test_bad_events_raise():
    t = DevCardTracker(2, viewer=0)
    with pytest.raises(ValueError):
        t.bought(1, 1, KNIGHT)  # can't see an opponent's card
    with pytest.raises(ValueError):
        t.bought(0, 1)  # own draws must name the card
    t.bought(1, 3)
    with pytest.raises(ValueError):
        t.played(1, KNIGHT, 3)  # bought this turn
    with pytest.raises(ValueError):
        t.played(0, KNIGHT, 4)  # viewer holds none
    full = DevCardTracker(2, viewer=0)
    for i in range(sum(DEV_DECK)):
        full.bought(1, i)
    with pytest.raises(ValueError):
        full.bought(1, 99)
