"""Dice models for 2d6 games.

`make_dice(settings)` returns the model for `settings.dice_mode`:

- `"random"`: two independent fair dice.
- `"balanced"`: Colonist-style balanced dice (I-12). A 36-card deck of every
  ordered dice pair, reshuffled when fewer than 13 cards remain, with two
  adjustments on top of the card weights:
    * recency: each appearance of a sum in the last 5 rolls cuts its weight by
      34% (1 -> x0.66, 2 -> x0.32, 3+ -> x0).
    * sevens: the 7 weight is scaled per roller so each player gets about 1/N
      of the sevens, and a player who rolled the last 7s is less likely to roll
      the next one (streak).
  The constants and order of operations follow Colonist's published dice code
  (linked from blog.colonist.io/designing-balanced-dice). Where the blog prose
  and the code differ, this follows the code. See ARCHITECTURE.md 5.8.

Dice state is plain lists and ints so rules modules can copy it cheaply, and
it holds no RNG: callers pass the RNG for the dice stream. Everything in it can
be derived from the public roll history, so views may expose it and
`determinize` keeps it unchanged.

`probabilities(seat)` gives the exact distribution of the next sum if `seat`
rolls now, and `outcomes(seat)` lists the sums that can come up with their
odds. Search bots use them for chance nodes, and learning bots as features.

`observe(total, seat, pair)` advances the dice by a roll that was decided
somewhere else: a chance outcome picked by search, a replayed game, or a game
on another site. It raises DiceError for a roll this model can't produce (for
example a sum with no cards left in the deck), so a dice model that doesn't
match the source game fails loudly instead of corrupting the odds.
"""

from __future__ import annotations

import random

from .settings import GameSettings, SettingsError

SUMS = tuple(range(2, 13))
# Every ordered pair (d1, d2); index i -> PAIRS[i].
PAIRS = tuple((a, b) for a in range(1, 7) for b in range(1, 7))
_PAIRS_BY_SUM = {s: tuple(i for i, (a, b) in enumerate(PAIRS) if a + b == s) for s in SUMS}
_FAIR = tuple(len(_PAIRS_BY_SUM[s]) / 36 for s in SUMS)


class DiceError(ValueError):
    """A roll the dice model can't produce, or a malformed roll."""


def _check_roll(total: int, pair: tuple[int, int] | None) -> None:
    if total not in SUMS:
        raise DiceError(f"roll total must be 2..12, got {total!r}")
    if pair is not None:
        if len(pair) != 2 or not all(isinstance(d, int) and 1 <= d <= 6 for d in pair):
            raise DiceError(f"dice must be two ints in 1..6, got {pair!r}")
        if pair[0] + pair[1] != total:
            raise DiceError(f"dice {pair!r} don't add up to {total}")


def _default_pair(total: int) -> tuple[int, int]:
    return (1, total - 1) if total <= 7 else (total - 6, 6)


class RandomDice:
    """Two fair, independent dice. Stateless."""

    mode = "random"

    def roll(self, rng: random.Random, seat: int) -> tuple[int, int]:
        return rng.randint(1, 6), rng.randint(1, 6)

    def probabilities(self, seat: int) -> tuple[float, ...]:
        """P(sum) for sums 2..12."""
        return _FAIR

    def outcomes(self, seat: int) -> tuple[tuple[int, float], ...]:
        """(sum, probability) for every sum that can come up next."""
        return tuple(zip(SUMS, _FAIR))

    def observe(self, total: int, seat: int, pair: tuple[int, int] | None = None) -> tuple[int, int]:
        """Record a roll decided elsewhere. Random dice keep no state, so this only validates it."""
        _check_roll(total, pair)
        return tuple(pair) if pair is not None else _default_pair(total)

    def copy(self) -> RandomDice:
        return self


class BalancedDice:
    """Colonist-style balanced dice. See the module docstring."""

    mode = "balanced"

    DECK_SIZE = 36
    MIN_CARDS_BEFORE_RESHUFFLE = 13  # reshuffle when cards_left < 13, i.e. at 12 left
    RECENT_MEMORY = 5
    RECENT_REDUCTION = 0.34
    SEVEN_STREAK_REDUCTION = 0.4

    __slots__ = ("num_players", "in_deck", "cards_left", "recent", "sevens", "streak_seat", "streak_count")

    def __init__(self, num_players: int) -> None:
        self.num_players = num_players
        self.in_deck = [1] * self.DECK_SIZE  # 1 if PAIRS[i] is still in the deck
        self.cards_left = self.DECK_SIZE
        self.recent: list[int] = []  # last RECENT_MEMORY sums, oldest first
        # Sevens rolled per seat. A seat is added on its first roll of any kind,
        # and the 7 balance uses the number of seats added so far.
        self.sevens: dict[int, int] = {}
        self.streak_seat: int | None = None  # seat that rolled the latest 7(s)
        self.streak_count = 0  # how many 7s in a row that seat has rolled (other sums don't reset it)

    # ---- public API ---------------------------------------------------------

    def roll(self, rng: random.Random, seat: int) -> tuple[int, int]:
        in_deck, cards_left = self._next_deck()
        weights = self._weights(seat, in_deck, cards_left)
        total = sum(weights)
        t = rng.random() * total
        chosen = SUMS[-1]
        for s, w in zip(SUMS, weights):
            if w > 0 and t <= w:
                chosen = s
                break
            t -= w

        options = [i for i in _PAIRS_BY_SUM[chosen] if in_deck[i]]
        pair_index = options[rng.randrange(len(options))]
        self._commit(seat, chosen, pair_index)
        return PAIRS[pair_index]

    def observe(self, total: int, seat: int, pair: tuple[int, int] | None = None) -> tuple[int, int]:
        """Record a roll decided elsewhere and return the pair taken from the deck.

        With `pair` (when both dice were shown), that exact card is taken. Without
        it, the first remaining card for `total` is taken. Which card doesn't change
        any later odds, since only the count left per sum matters.

        Raises DiceError and leaves the dice unchanged if the model gives this roll
        zero probability: no card of that sum (or that pair) is left, or recency or
        the sevens adjustment has ruled it out. That means the source game isn't
        using these dice, or a roll was missed."""
        _check_roll(total, pair)
        in_deck, cards_left = self._next_deck()
        if self._weights(seat, in_deck, cards_left)[SUMS.index(total)] <= 0:
            left = sum(in_deck[i] for i in _PAIRS_BY_SUM[total])
            raise DiceError(
                f"seat {seat} can't roll {total} with balanced dice here "
                f"({left} card(s) of {total} left of {cards_left}; recent rolls {self.recent})"
            )
        options = [i for i in _PAIRS_BY_SUM[total] if in_deck[i]]
        if pair is None:
            pair_index = options[0]
        else:
            pair_index = PAIRS.index(tuple(pair))
            if pair_index not in options:
                raise DiceError(f"dice {tuple(pair)!r} were already drawn in this deck cycle")
        self._commit(seat, total, pair_index)
        return PAIRS[pair_index]

    def probabilities(self, seat: int) -> tuple[float, ...]:
        """Exact P(sum) for sums 2..12 if `seat` rolls next. Doesn't change state."""
        in_deck, cards_left = self._next_deck()
        weights = self._weights(seat, in_deck, cards_left)
        total = sum(weights)
        return tuple(w / total for w in weights)

    def outcomes(self, seat: int) -> tuple[tuple[int, float], ...]:
        """(sum, probability) for every sum `seat` can roll next. Impossible sums are left out."""
        return tuple((s, p) for s, p in zip(SUMS, self.probabilities(seat)) if p > 0)

    def copy(self) -> BalancedDice:
        new = BalancedDice.__new__(BalancedDice)
        new.num_players = self.num_players
        new.in_deck = self.in_deck[:]
        new.cards_left = self.cards_left
        new.recent = self.recent[:]
        new.sevens = dict(self.sevens)
        new.streak_seat = self.streak_seat
        new.streak_count = self.streak_count
        return new

    # ---- internals ----------------------------------------------------------

    def _next_deck(self) -> tuple[list[int], int]:
        """The deck the next roll draws from, reshuffled if one is due. Doesn't change state."""
        if self.cards_left < self.MIN_CARDS_BEFORE_RESHUFFLE:
            return [1] * self.DECK_SIZE, self.DECK_SIZE
        return self.in_deck, self.cards_left

    def _commit(self, seat: int, total: int, pair_index: int) -> None:
        if self.cards_left < self.MIN_CARDS_BEFORE_RESHUFFLE:
            self._reshuffle()
        if not self.in_deck[pair_index]:  # callers pick from the deck; a count must never go below 0
            raise DiceError(f"dice {PAIRS[pair_index]!r} were already drawn in this deck cycle")
        self.sevens.setdefault(seat, 0)
        self.in_deck[pair_index] = 0
        self.cards_left -= 1
        self.recent.append(total)
        if len(self.recent) > self.RECENT_MEMORY:
            del self.recent[0]
        if total == 7:
            self.sevens[seat] += 1
            if self.streak_seat == seat:
                self.streak_count += 1
            else:
                self.streak_seat, self.streak_count = seat, 1

    def _reshuffle(self) -> None:
        # Only the deck is restored. Recent rolls, seven totals and the streak carry over.
        self.in_deck = [1] * self.DECK_SIZE
        self.cards_left = self.DECK_SIZE

    def _weights(self, seat: int, in_deck: list[int], cards_left: int) -> list[float]:
        weights = []
        for s in SUMS:
            remaining = sum(in_deck[i] for i in _PAIRS_BY_SUM[s])
            w = remaining / cards_left
            w *= max(0.0, 1.0 - self.RECENT_REDUCTION * self.recent.count(s))
            weights.append(w)
        if self.num_players >= 2:
            weights[SUMS.index(7)] *= min(2.0, max(0.0, self._seven_imbalance(seat) + self._seven_streak(seat)))
        if sum(weights) <= 0:
            # Recency removed every sum left in the deck. Colonist falls back to a
            # fixed 3+4 here; using the plain card weights keeps the roll random.
            weights = [sum(in_deck[i] for i in _PAIRS_BY_SUM[s]) / cards_left for s in SUMS]
        return weights

    def _seven_imbalance(self, seat: int) -> float:
        seats = len(self.sevens) + (seat not in self.sevens)
        total = sum(self.sevens.values())
        if total < seats:
            return 1.0
        ideal = 1.0 / seats
        share = self.sevens.get(seat, 0) / total
        return 1.0 + (ideal - share) / ideal

    def _seven_streak(self, seat: int) -> float:
        if self.streak_seat is None:
            return 0.0
        sign = -1.0 if self.streak_seat == seat else 1.0
        return sign * self.SEVEN_STREAK_REDUCTION * self.streak_count


Dice = RandomDice | BalancedDice


def make_dice(settings: GameSettings) -> Dice:
    if settings.dice_mode == "random":
        return RandomDice()
    if settings.dice_mode == "balanced":
        return BalancedDice(settings.num_players)
    raise SettingsError(f"unknown dice_mode {settings.dice_mode!r} (known: 'random', 'balanced')")
