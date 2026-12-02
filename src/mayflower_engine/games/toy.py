"""Toy game for exercising the harness before the real rules exist.

It is deliberately tiny, but has everything the harness has to cope with:
any player count, a configurable VP target, chance (a die and a deck of
charms), hidden information (charm hands), player interaction (thief),
player-to-player trading with out-of-turn responses, and a public event log.

Rules:
- On your turn you first roll a d6 and gain that many coins.
- Then, any number of times: buy 1 VP for 6 coins, or draw a hidden charm
  for 3 coins. You may play at most one charm per turn:
    gold  -> +3 coins      thief -> take up to 2 coins from another player
    star  -> +1 VP
- Trade: offer 2 coins for one charm of a named type (at most
  settings.max_trade_offers_per_turn offers per turn). Every other player,
  in seat order, accepts (only if they hold that charm) or rejects; then the
  offerer confirms with one acceptor or cancels.
- End your turn whenever you like. Reaching vp_to_win wins immediately.
- If settings.max_turns is set and reached, the game ends with no winner.

The deck is kept as counts per charm, and a draw picks a random remaining card
at draw time, so there's no hidden deck order. That makes chance_outcomes()
exact, and it is the pattern Catan's development deck should follow. Each view
carries `unseen`: the charms this seat can't see (the deck plus everyone
else's hand), which is the pool determinize() deals opponents' hands from.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from ..events import EventLog, EventView
from ..game import Game, IllegalMove
from ..settings import GameSettings

GOLD, THIEF, STAR = 0, 1, 2
CHARM_NAMES = ("gold", "thief", "star")
DECK_COUNTS = (10, 6, 4)

POINT_COST = 6
CHARM_COST = 3

ROLL = ("roll",)
BUY = ("buy",)
DRAW = ("draw",)
END = ("end",)
PLAY_GOLD = ("gold",)
PLAY_STAR = ("star",)


ACCEPT = ("accept",)
REJECT = ("reject",)
CANCEL = ("cancel",)
OFFER_COINS = 2

_SAMPLE = object()  # passed by apply(): let the state's RNG decide chance


def play_thief(target: int) -> tuple[str, int]:
    return ("thief", target)


def offer(coins: int, charm: int) -> tuple[str, int, int]:
    return ("offer", coins, charm)


def confirm(partner: int) -> tuple[str, int]:
    return ("confirm", partner)


@dataclass
class ToyState:
    settings: GameSettings
    rng: random.Random
    coins: list[int]
    vp: list[int]
    hands: list[list[int]]  # hands[seat][charm] = count  (hidden)
    deck: list[int]  # deck[charm] = cards left; a draw picks one at random  (hidden)
    played: list[int]  # charms played so far, by type (public)
    turn_player: int = 0
    phase: str = "roll"  # "roll" | "main" | "respond" | "confirm" | "over"
    turn: int = 0
    played_charm: bool = False
    winner: int | None = None
    offers_made: int = 0
    offer: tuple[int, int] | None = None  # (coins, charm) on the table
    responders: tuple[int, ...] = ()  # still to answer, in order
    acceptors: tuple[int, ...] = ()
    events: EventLog | None = None


@dataclass(frozen=True)
class ToyView:
    seat: int
    settings: GameSettings
    turn_player: int
    phase: str
    turn: int
    played_charm: bool
    winner: int | None
    coins: tuple[int, ...]
    vp: tuple[int, ...]
    own_hand: tuple[int, ...]
    hand_sizes: tuple[int, ...]
    deck_size: int
    unseen: tuple[int, ...]  # unseen[charm]: in the deck or in another seat's hand
    played: tuple[int, ...]
    offers_made: int
    offer: tuple[int, int] | None
    responders: tuple[int, ...]
    acceptors: tuple[int, ...]
    events: EventView  # everything this seat has seen, in order


class ToyGame(Game[ToyState, ToyView, tuple]):
    name = "toy"

    def new_game(self, settings: GameSettings, seed: int) -> ToyState:
        settings.require_supported(player_counts=range(2, 7))
        rng = random.Random(seed)
        n = settings.num_players
        return ToyState(
            settings=settings,
            rng=rng,
            coins=[0] * n,
            vp=[0] * n,
            hands=[[0, 0, 0] for _ in range(n)],
            deck=list(DECK_COUNTS),
            played=[0, 0, 0],
            events=EventLog(n),
        )

    def current_player(self, state: ToyState) -> int | None:
        if state.phase == "over":
            return None
        if state.phase == "respond":
            return state.responders[0]
        return state.turn_player

    def is_terminal(self, state: ToyState) -> bool:
        return state.phase == "over"

    def winner(self, state: ToyState) -> int | None:
        return state.winner

    def legal_moves(self, state: ToyState) -> list[tuple]:
        if state.phase == "over":
            return []
        if state.phase == "roll":
            return [ROLL]
        if state.phase == "respond":
            responder = state.responders[0]
            return ([ACCEPT] if state.hands[responder][state.offer[1]] else []) + [REJECT]
        if state.phase == "confirm":
            return [confirm(a) for a in state.acceptors] + [CANCEL]
        p = state.turn_player
        moves: list[tuple] = []
        if state.coins[p] >= POINT_COST:
            moves.append(BUY)
        if state.coins[p] >= CHARM_COST and sum(state.deck):
            moves.append(DRAW)
        if not state.played_charm:
            hand = state.hands[p]
            if hand[GOLD]:
                moves.append(PLAY_GOLD)
            if hand[STAR]:
                moves.append(PLAY_STAR)
            if hand[THIEF]:
                moves.extend(play_thief(t) for t in range(len(state.coins)) if t != p and state.coins[t] > 0)
        if state.offers_made < state.settings.max_trade_offers_per_turn and state.coins[p] >= OFFER_COINS:
            moves.extend(offer(OFFER_COINS, charm) for charm in range(len(CHARM_NAMES)))
        moves.append(END)
        return moves

    def _check_legal(self, state: ToyState, move: tuple) -> None:
        if move not in self.legal_moves(state):
            raise IllegalMove(move, f"not legal for seat {self.current_player(state)} in phase {state.phase!r}")

    def chance_outcomes(self, state: ToyState, move: tuple) -> tuple[tuple[object, float], ...]:
        self._check_legal(state, move)
        if move[0] == "roll":
            return tuple((value, 1 / 6) for value in range(1, 7))
        if move[0] == "draw":
            left = sum(state.deck)
            return tuple((charm, n / left) for charm, n in enumerate(state.deck) if n)
        return ((None, 1.0),)

    def apply_chance(self, state: ToyState, move: tuple, outcome: object) -> ToyState:
        if outcome not in dict(self.chance_outcomes(state, move)):
            raise IllegalMove(move, f"chance outcome {outcome!r} can't happen here")
        return self._apply(state, move, outcome)

    def apply(self, state: ToyState, move: tuple) -> ToyState:
        self._check_legal(state, move)
        return self._apply(state, move, _SAMPLE)

    def _apply(self, state: ToyState, move: tuple, outcome: object) -> ToyState:
        s = self.copy(state)
        actor = self.current_player(s)
        p = s.turn_player
        kind = move[0]
        log = s.events.append  # log(event) is public; log(event, {seat}) is private
        if kind == "roll":
            value = s.rng.randint(1, 6) if outcome is _SAMPLE else outcome
            s.coins[p] += value
            s.phase = "main"
            log(("roll", p, value))
        elif kind == "buy":
            s.coins[p] -= POINT_COST
            s.vp[p] += 1
            log(("buy", p))
        elif kind == "draw":
            s.coins[p] -= CHARM_COST
            if outcome is _SAMPLE:
                pick = s.rng.randrange(sum(s.deck))
                charm = 0
                while pick >= s.deck[charm]:
                    pick -= s.deck[charm]
                    charm += 1
            else:
                charm = outcome
            s.deck[charm] -= 1
            s.hands[p][charm] += 1
            log(("draw", p))
            log(("drew", p, charm), {p})
        elif kind == "offer":
            s.offers_made += 1
            s.offer = (move[1], move[2])
            n = len(s.coins)
            s.responders = tuple((p + k) % n for k in range(1, n))
            s.acceptors = ()
            s.phase = "respond"
            log(("offer", p, move[1], move[2]))
        elif kind in ("accept", "reject"):
            if kind == "accept":
                s.acceptors += (actor,)
            s.responders = s.responders[1:]
            log((kind, actor))
            if not s.responders:
                if s.acceptors:
                    s.phase = "confirm"
                else:
                    s.phase, s.offer = "main", None
        elif kind == "confirm":
            coins, charm = s.offer
            partner = move[1]
            s.coins[p] -= coins
            s.coins[partner] += coins
            s.hands[partner][charm] -= 1
            s.hands[p][charm] += 1
            s.offer, s.acceptors, s.phase = None, (), "main"
            log(("trade", p, partner, coins, charm))
        elif kind == "cancel":
            s.offer, s.acceptors, s.phase = None, (), "main"
            log(("cancel", p))
        elif kind in ("gold", "star", "thief"):
            charm = CHARM_NAMES.index(kind)
            s.hands[p][charm] -= 1
            s.played[charm] += 1
            s.played_charm = True
            if charm == GOLD:
                s.coins[p] += 3
            elif charm == STAR:
                s.vp[p] += 1
            else:
                taken = min(2, s.coins[move[1]])
                s.coins[move[1]] -= taken
                s.coins[p] += taken
            log(("play", p, kind) + ((move[1],) if kind == "thief" else ()))
        elif kind == "end":
            s.turn += 1
            s.turn_player = (p + 1) % len(s.coins)
            s.phase = "roll"
            s.played_charm = False
            s.offers_made = 0
            log(("end", p))
            if s.settings.max_turns is not None and s.turn >= s.settings.max_turns:
                s.phase = "over"

        if s.vp[p] >= s.settings.vp_to_win:
            s.phase = "over"
            s.winner = p
        return s

    def copy(self, state: ToyState) -> ToyState:
        rng = random.Random()
        rng.setstate(state.rng.getstate())
        return ToyState(
            settings=state.settings,
            rng=rng,
            coins=state.coins[:],
            vp=state.vp[:],
            hands=[h[:] for h in state.hands],
            deck=state.deck[:],
            played=state.played[:],
            turn_player=state.turn_player,
            phase=state.phase,
            turn=state.turn,
            played_charm=state.played_charm,
            winner=state.winner,
            offers_made=state.offers_made,
            offer=state.offer,
            responders=state.responders,
            acceptors=state.acceptors,
            events=state.events.copy(),
        )

    def view_for(self, state: ToyState, seat: int) -> ToyView:
        return ToyView(
            seat=seat,
            settings=state.settings,
            turn_player=state.turn_player,
            phase=state.phase,
            turn=state.turn,
            played_charm=state.played_charm,
            winner=state.winner,
            coins=tuple(state.coins),
            vp=tuple(state.vp),
            own_hand=tuple(state.hands[seat]),
            hand_sizes=tuple(sum(h) for h in state.hands),
            deck_size=sum(state.deck),
            unseen=tuple(DECK_COUNTS[c] - state.played[c] - state.hands[seat][c] for c in range(len(DECK_COUNTS))),
            played=tuple(state.played),
            offers_made=state.offers_made,
            offer=state.offer,
            responders=state.responders,
            acceptors=state.acceptors,
            events=state.events.view(seat),
        )

    def determinize(self, view: ToyView, rng: random.Random) -> ToyState:
        # Deal opponents' hands from the unseen pool; what's left is the deck.
        unseen = [c for c, n in enumerate(view.unseen) for _ in range(n)]
        rng.shuffle(unseen)
        hands = []
        for seat, size in enumerate(view.hand_sizes):
            if seat == view.seat:
                hands.append(list(view.own_hand))
                continue
            hand = [0, 0, 0]
            for _ in range(size):
                hand[unseen.pop()] += 1
            hands.append(hand)
        assert len(unseen) == view.deck_size
        deck = [0] * len(DECK_COUNTS)
        for c in unseen:
            deck[c] += 1
        return ToyState(
            settings=view.settings,
            rng=random.Random(rng.getrandbits(64)),
            coins=list(view.coins),
            vp=list(view.vp),
            hands=hands,
            deck=deck,
            played=list(view.played),
            turn_player=view.turn_player,
            phase=view.phase,
            turn=view.turn,
            played_charm=view.played_charm,
            winner=view.winner,
            offers_made=view.offers_made,
            offer=view.offer,
            responders=view.responders,
            acceptors=view.acceptors,
            events=EventLog.from_view(view.events, view.seat, len(view.coins)),
        )

