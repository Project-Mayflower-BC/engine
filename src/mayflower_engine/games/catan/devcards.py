"""Development cards one seat can't see, tracked as a pool.

One `DevCardTracker` belongs to one viewer. It is fed only what that viewer may
know: public buys and plays, the viewer's own draws, and whether the robber was
on a seat's hexes during its turn. From that it gives:

- `unseen()`: counts per card type that the viewer can't see. That is the deck
  plus every opponent's hidden cards, and it is the pool that opponents' hands
  are dealt from in `determinize`.
- `hidden_count(seat)`, `card_ages(seat, turn)`: public facts about each
  opponent's unplayed cards.
- `p_knight(seat)`, `expected_hand(seat)`: odds for an opponent's hidden cards,
  updated by the evidence below.
- `own_draw_odds()`: the odds of the viewer's own next draw.
- `sample_hands(rng)`: opponents' hidden cards for one determinization.

Evidence: a seat that holds a card it could play, has the robber on its hexes
during its own turn, and plays no development card that turn probably has no
Knight among those cards. Each such pass multiplies the odds of "a Knight among
the cards that were playable then" by (1 - knight_play_rate * pressure).
`pressure` (0..1) says how much the robber hurt. Pass 1.0 for a blocked
high-value hex, or something smaller for a hex that barely matters.
`knight_play_rate` is how often a player holding a Knight would play it then.
It is a model parameter, so fit it from games rather than trusting the default.
Lowering the Knight odds raises the odds of everything else, mostly VP cards,
since there are 5 of them.

How it's computed: an opponent's hidden cards are a uniform draw from the
unseen pool, in buy order, and the cards that were playable at a pass are a
prefix of that order. So the evidence only depends on the position of the
first Knight in the order, and the posterior over that position is exact for
one seat. Seats are treated one at a time (the joint over several opponents
is approximate). When an opponent plays a card, the oldest card they could
have played is the one removed.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

KNIGHT, VICTORY_POINT, ROAD_BUILDING, YEAR_OF_PLENTY, MONOPOLY = range(5)
DEV_CARD_NAMES = ("knight", "victory_point", "road_building", "year_of_plenty", "monopoly")
DEV_DECK = (14, 5, 2, 2, 2)  # base game, 25 cards


@dataclass
class _Seat:
    buy_turns: list[int] = field(default_factory=list)  # hidden cards, oldest first
    passes: list[tuple[int, float]] = field(default_factory=list)  # (turn, factor) of knight passes
    played_turn: int | None = None  # last turn a dev card was played
    pass_count: int = 0


class DevCardTracker:
    def __init__(
        self, num_players: int, viewer: int, deck: tuple[int, ...] = DEV_DECK, knight_play_rate: float = 0.8
    ) -> None:
        if not 0.0 <= knight_play_rate <= 1.0:
            raise ValueError("knight_play_rate must be in [0, 1]")
        self.num_players = num_players
        self.viewer = viewer
        self.deck_total = list(deck)
        self.knight_play_rate = knight_play_rate
        self.revealed = [0] * len(deck)  # cards played by anyone (all public)
        self.own_hand = [0] * len(deck)  # the viewer's unplayed cards
        self.seats = [_Seat() for _ in range(num_players)]

    # ---- events ---------------------------------------------------------------

    def bought(self, seat: int, turn: int, card: int | None = None) -> None:
        """`seat` bought a card on `turn`. `card` is given only when seat is the viewer."""
        if seat == self.viewer:
            if card is None:
                raise ValueError("the viewer's own draws must say which card")
            self.own_hand[card] += 1
        elif card is not None:
            raise ValueError("the viewer can't see an opponent's card")
        if self.deck_left() <= 0:
            raise ValueError("bought a card from an empty deck")
        self.seats[seat].buy_turns.append(turn)

    def played(self, seat: int, card: int, turn: int) -> None:
        """`seat` played `card` (public), which must have been bought before `turn`."""
        s = self.seats[seat]
        if seat == self.viewer:
            if not self.own_hand[card]:
                raise ValueError(f"viewer played a {DEV_CARD_NAMES[card]} it doesn't hold")
            self.own_hand[card] -= 1
        if card != VICTORY_POINT:
            playable = [i for i, t in enumerate(s.buy_turns) if t < turn]
            if not playable:
                raise ValueError(f"seat {seat} played a card on turn {turn} with none bought before it")
            del s.buy_turns[playable[0]]
            s.played_turn = turn
        else:
            if not s.buy_turns:
                raise ValueError(f"seat {seat} revealed a VP card it doesn't hold")
            del s.buy_turns[0]
        self.revealed[card] += 1

    def turn_ended(self, seat: int, turn: int, robber_on_seat: bool, pressure: float = 1.0) -> None:
        """Call at the end of each of `seat`'s turns. `robber_on_seat`: the robber sat on one of
        its hexes during the turn. Counts a pass if the seat could have played a Knight and
        played no development card at all."""
        s = self.seats[seat]
        if seat == self.viewer or not robber_on_seat or s.played_turn == turn:
            return
        if not any(t < turn for t in s.buy_turns):
            return
        factor = 1.0 - self.knight_play_rate * max(0.0, min(1.0, pressure))
        s.passes.append((turn, factor))
        s.pass_count += 1

    # ---- what the viewer knows -------------------------------------------------

    def deck_left(self) -> int:
        bought = sum(len(s.buy_turns) for s in self.seats) + sum(self.revealed)
        return sum(self.deck_total) - bought

    def unseen(self) -> tuple[int, ...]:
        """Cards the viewer can't see, per type: the deck plus opponents' hidden cards."""
        return tuple(t - r - o for t, r, o in zip(self.deck_total, self.revealed, self.own_hand))

    def hidden_count(self, seat: int) -> int:
        return len(self.seats[seat].buy_turns)

    def card_ages(self, seat: int, turn: int) -> tuple[int, ...]:
        """Turns each of `seat`'s unplayed cards has been held, oldest first."""
        return tuple(turn - t for t in self.seats[seat].buy_turns)

    def pass_count(self, seat: int) -> int:
        """Turns `seat` kept a playable card with the robber on it and played nothing."""
        return self.seats[seat].pass_count

    def p_knight(self, seat: int) -> float:
        """Probability that `seat` holds at least one Knight."""
        if seat == self.viewer:
            return float(self.own_hand[KNIGHT] > 0)
        post = self._first_knight_posterior(seat, self.unseen())
        return 1.0 - post[-1]

    def expected_hand(self, seat: int) -> tuple[float, ...]:
        """Expected count of each card type among `seat`'s hidden cards."""
        if seat == self.viewer:
            return tuple(float(c) for c in self.own_hand)
        return self._expected_hand(seat, self.unseen())

    def own_draw_odds(self) -> tuple[float, ...]:
        """Odds of each type for the viewer's next draw: the unseen pool minus what opponents
        are expected to hold."""
        pool = list(self.unseen())
        for seat in range(self.num_players):
            if seat != self.viewer:
                for t, e in enumerate(self.expected_hand(seat)):
                    pool[t] -= e
        total = sum(pool)
        if total <= 1e-9:
            return tuple(0.0 for _ in pool)
        return tuple(max(0.0, x) / total for x in pool)

    def sample_hands(self, rng: random.Random) -> dict[int, list[int]]:
        """Opponents' hidden cards (counts per type) for one determinization. Seats are dealt
        in order from what's left of the unseen pool, each from its own posterior."""
        pool = list(self.unseen())
        hands: dict[int, list[int]] = {}
        for seat in range(self.num_players):
            if seat == self.viewer:
                continue
            k = self.hidden_count(seat)
            post = self._first_knight_posterior(seat, tuple(pool))
            j = rng.choices(range(len(post)), weights=post)[0] if sum(post) > 0 else len(post) - 1
            hand = [0] * len(pool)
            non_knights = [t for t in range(len(pool)) if t != KNIGHT for _ in range(pool[t])]
            rng.shuffle(non_knights)
            first = min(j, k)  # cards before the first Knight (all k if there's none)
            for t in non_knights[:first]:
                hand[t] += 1
                pool[t] -= 1
            if j < k:
                hand[KNIGHT] += 1
                pool[KNIGHT] -= 1
                rest = [t for t in range(len(pool)) for _ in range(pool[t])]
                rng.shuffle(rest)
                for t in rest[: k - j - 1]:
                    hand[t] += 1
                    pool[t] -= 1
            hands[seat] = hand
        return hands

    # ---- internals ---------------------------------------------------------------

    def _first_knight_posterior(self, seat: int, pool: tuple[int, ...]) -> list[float]:
        """P(first Knight in buy order is card j) for j in 0..k-1, then P(no Knight), given passes."""
        s = self.seats[seat]
        k = len(s.buy_turns)
        n, knights = sum(pool), pool[KNIGHT]
        others = n - knights
        prior = []
        p_others_so_far = 1.0
        for j in range(k):
            prior.append(p_others_so_far * (knights / (n - j) if n - j > 0 else 0.0))
            p_others_so_far *= (others - j) / (n - j) if n - j > 0 and others - j > 0 else 0.0
        prior.append(p_others_so_far)
        # A pass on `turn` counts against Knights among the cards bought before it.
        playable_at = [sum(1 for t in s.buy_turns if t < turn) for turn, _ in s.passes]
        post = []
        for j, p in enumerate(prior):
            like = 1.0
            for m, (_, factor) in zip(playable_at, s.passes):
                if j < m:
                    like *= factor
            post.append(p * like)
        total = sum(post)
        return [x / total for x in post] if total > 0 else prior

    def _expected_hand(self, seat: int, pool: tuple[int, ...]) -> tuple[float, ...]:
        k = self.hidden_count(seat)
        n, knights = sum(pool), pool[KNIGHT]
        others = n - knights
        post = self._first_knight_posterior(seat, pool)
        expected = [0.0] * len(pool)
        for j, p in enumerate(post):
            if p == 0:
                continue
            first = min(j, k)  # non-Knights drawn before the first Knight
            for t in range(len(pool)):
                if t != KNIGHT and others:
                    expected[t] += p * first * pool[t] / others
            if j < k:
                expected[KNIGHT] += p
                left = n - 1 - first
                if left > 0:
                    for t in range(len(pool)):
                        left_t = (knights - 1) if t == KNIGHT else pool[t] - first * pool[t] / others
                        expected[t] += p * (k - j - 1) * left_t / left
        return tuple(expected)
