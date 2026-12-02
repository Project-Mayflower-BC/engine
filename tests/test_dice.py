import random

import pytest

from mayflower_engine import GameSettings, SettingsError
from mayflower_engine.dice import PAIRS, SUMS, BalancedDice, DiceError, RandomDice, make_dice

FAIR = [min(s - 1, 13 - s) / 36 for s in SUMS]
SEVEN = SUMS.index(7)


def test_make_dice_follows_settings():
    assert isinstance(make_dice(GameSettings()), RandomDice)
    assert isinstance(make_dice(GameSettings(dice_mode="balanced")), BalancedDice)
    with pytest.raises(SettingsError):
        make_dice(GameSettings(dice_mode="loaded"))


def test_random_dice_probabilities_are_fair():
    assert RandomDice().probabilities(0) == pytest.approx(FAIR)


def test_fresh_balanced_deck_is_fair():
    assert BalancedDice(4).probabilities(0) == pytest.approx(FAIR)


def test_deck_cycle_draws_each_pair_once_then_reshuffles_below_13():
    dice, rng = BalancedDice(2), random.Random(1)
    drawn = [dice.roll(rng, i % 2) for i in range(24)]
    assert len(set(drawn)) == 24  # no card drawn twice in one deck cycle
    assert dice.cards_left == 12
    dice.roll(rng, 0)  # 12 left (< 13): reshuffle first, then draw
    assert dice.cards_left == 35


def test_recent_rolls_reduce_weight_by_34_percent_each():
    dice = BalancedDice(4)
    eight = SUMS.index(8)
    dice.recent = [8]
    p1 = dice.probabilities(0)
    dice.recent = [8, 8]
    p2 = dice.probabilities(0)
    dice.recent = [8, 8, 8]
    p3 = dice.probabilities(0)

    def ratio(p):  # weight of 8 relative to 6, which is untouched and has the same card count
        return p[eight] / p[SUMS.index(6)]

    assert ratio(p1) == pytest.approx(0.66)
    assert ratio(p2) == pytest.approx(0.32)
    assert p3[eight] == 0


def test_seven_streak_moves_sevens_away_from_the_last_roller():
    dice = BalancedDice(2)
    dice.sevens = {0: 1, 1: 0}
    dice.streak_seat, dice.streak_count = 0, 1
    # 1 seven < 2 seats, so only the streak applies: x0.6 for seat 0, x1.4 for seat 1.
    six = SUMS.index(6)  # 6 and 8 have 5 cards, 7 has 6
    assert dice.probabilities(0)[SEVEN] / dice.probabilities(0)[six] == pytest.approx(6 / 5 * 0.6)
    assert dice.probabilities(1)[SEVEN] / dice.probabilities(1)[six] == pytest.approx(6 / 5 * 1.4)


def test_seven_imbalance_targets_an_equal_share():
    dice = BalancedDice(2)
    dice.sevens = {0: 3, 1: 1}  # seat 0 has 75%, ideal is 50%
    six = SUMS.index(6)
    assert dice.probabilities(0)[SEVEN] / dice.probabilities(0)[six] == pytest.approx(6 / 5 * 0.5)
    assert dice.probabilities(1)[SEVEN] / dice.probabilities(1)[six] == pytest.approx(6 / 5 * 1.5)


def test_probabilities_match_sampled_rolls():
    rng = random.Random(7)
    dice = BalancedDice(4)
    for i in range(30):  # reach a non-trivial deck, recency and seven state
        dice.roll(rng, i % 4)
    seat = 30 % 4
    expected = dice.probabilities(seat)
    n = 40_000
    counts = [0] * len(SUMS)
    for _ in range(n):
        a, b = dice.copy().roll(rng, seat)
        counts[SUMS.index(a + b)] += 1
    for got, want in zip(counts, expected):
        assert got / n == pytest.approx(want, abs=0.01)


def test_same_seed_same_rolls_and_copy_is_independent():
    def rolls(seed):
        dice, rng = BalancedDice(4), random.Random(seed)
        return [dice.roll(rng, i % 4) for i in range(100)]

    assert rolls(3) == rolls(3)

    dice, rng = BalancedDice(4), random.Random(0)
    for i in range(10):
        dice.roll(rng, i % 4)
    snapshot = dice.copy()
    before = (snapshot.in_deck[:], snapshot.cards_left, snapshot.recent[:], dict(snapshot.sevens))
    for i in range(10):
        dice.roll(rng, i % 4)
    assert (snapshot.in_deck, snapshot.cards_left, snapshot.recent, snapshot.sevens) == before


def test_long_run_is_close_to_fair_and_sevens_are_shared():
    dice, rng = BalancedDice(4), random.Random(11)
    n = 24_000
    counts = [0] * len(SUMS)
    for i in range(n):
        a, b = dice.roll(rng, i % 4)
        assert (a, b) in PAIRS
        counts[SUMS.index(a + b)] += 1
    for got, fair in zip(counts, FAIR):
        assert got / n == pytest.approx(fair, abs=0.02)
    shares = [dice.sevens[s] / sum(dice.sevens.values()) for s in range(4)]
    assert max(shares) - min(shares) < 0.02


# ---- observed rolls (replays, other sites, chance outcomes chosen by search) ----


def _state(dice):
    return (dice.in_deck[:], dice.cards_left, dice.recent[:], dict(dice.sevens), dice.streak_seat, dice.streak_count)


def test_observe_matches_roll():
    """Feeding a twin the rolls that one copy made gives identical dice state and odds."""
    rolled, observed, rng = BalancedDice(4), BalancedDice(4), random.Random(5)
    for i in range(200):  # several deck cycles
        pair = rolled.roll(rng, i % 4)
        assert observed.observe(sum(pair), i % 4, pair) == pair
        assert _state(observed) == _state(rolled)
    assert observed.probabilities(0) == rolled.probabilities(0)


def test_observe_without_pair_gives_the_same_odds():
    rolled, observed, rng = BalancedDice(2), BalancedDice(2), random.Random(9)
    for i in range(100):
        a, b = rolled.roll(rng, i % 2)
        observed.observe(a + b, i % 2)
        assert observed.probabilities(i % 2) == pytest.approx(rolled.probabilities(i % 2))


def test_observe_rejects_a_sum_with_no_cards_left_and_leaves_state_alone():
    """The pig's adapter bug: an exhausted counter wrapped from 0 to 255. Here it must raise."""
    dice = BalancedDice(2)
    dice.observe(2, 0)  # the only 2 in the deck
    dice.observe(3, 1)
    before = _state(dice)
    with pytest.raises(DiceError, match="can't roll 2"):
        dice.observe(2, 0)
    assert _state(dice) == before
    assert dice.probabilities(0)[SUMS.index(2)] == 0
    assert all(s != 2 for s, _ in dice.outcomes(0))


def test_observe_rejects_a_pair_already_drawn():
    dice = BalancedDice(2)
    dice.observe(7, 0, (3, 4))
    dice.observe(5, 1)
    with pytest.raises(DiceError, match="already drawn"):
        dice.observe(7, 0, (3, 4))
    dice.observe(7, 0, (4, 3))  # the other 3+4 card is fine


def test_observe_rejects_a_sum_ruled_out_by_recency():
    dice = BalancedDice(4)
    for i in range(3):
        dice.observe(8, i)  # 8 three times in the last 5 rolls: weight x0
    with pytest.raises(DiceError):
        dice.observe(8, 3)


def test_observe_reshuffles_like_roll():
    dice = BalancedDice(2)
    for i in range(24):
        a, b = PAIRS[i]
        dice.observe(a + b, i % 2, (a, b))
    assert dice.cards_left == 12
    dice.observe(2, 0, (1, 1))  # (1, 1) was drawn this cycle, but the deck reshuffles first
    assert dice.cards_left == 35


@pytest.mark.parametrize("total, pair", [(1, None), (13, None), (7, (3, 3)), (7, (0, 7)), (7, (3, 4, 0))])
def test_observe_rejects_malformed_rolls(total, pair):
    for dice in (RandomDice(), BalancedDice(2)):
        with pytest.raises(DiceError):
            dice.observe(total, 0, pair)


def test_outcomes_sum_to_one():
    dice, rng = BalancedDice(4), random.Random(2)
    for i in range(60):
        out = dice.outcomes(i % 4)
        assert sum(p for _, p in out) == pytest.approx(1.0)
        assert all(p > 0 for _, p in out)
        dice.roll(rng, i % 4)
    assert RandomDice().outcomes(0) == tuple(zip(SUMS, RandomDice().probabilities(0)))
