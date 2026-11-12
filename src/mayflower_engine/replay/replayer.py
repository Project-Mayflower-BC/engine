"""Replay a loaded Colonist game through CatanGame and report disagreements.

Every recorded action becomes one or more engine moves, applied with the
recorded chance outcome (the dice, the stolen card, the drawn card). Turn ends
aren't logged by Colonist, so an ("end",) move is inserted when another player
acts. The replay never trusts the recording to be legal: each move goes
through `apply`, so a move our rules reject is reported.

Hidden information is filled in as follows.

- Development cards an opponent bought: a first pass assigns each hidden buy a
  card so that every later play has a matching card bought on an earlier turn,
  then gives Victory Point cards to match the final VP breakdown. Cards still
  unaccounted for are guessed (they were never shown).
- Steals between two opponents: the stolen card is a *choice point*. If a later
  action fails (for example a build the thief can't afford), the replay
  backtracks to recent choice points and tries the other resources, most likely
  first. A failure no choice fixes is reported as a rules disagreement.

After each Colonist diff, the replay compares every hand size, and the
recording player's exact hand, with Colonist's own state. Production is
compared card for card with Colonist's payout log.

Issues are reported, not raised. On an action that can't be applied at all,
the replay records it, skips the action and carries on, so one disagreement
doesn't hide the rest.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from ..dice import BalancedDice, DiceError
from ..game import IllegalMove
from ..games.catan import state as S
from ..games.catan.constants import (
    DEV_DECK, KNIGHT, MONOPOLY, RESOURCE_NAMES, ROAD_BUILDING, VICTORY_POINT, YEAR_OF_PLENTY,
)
from ..games.catan.rules import (
    BUY_DEV, END, KNIGHT_MOVE, ROAD_BUILDING_MOVE, ROLL, YEAR_OF_PLENTY_MOVE, CatanGame, city, confirm, discard,
    maritime, monopoly, offer, road, robber, settlement, take, trade_rates,
)
from .colonist import Action, GameRecord

GAME = CatanGame()
TURN_ACTIONS = {"roll", "build", "buy_dev", "play_dev", "bank_trade"}
BACKTRACK_WINDOW = 200  # actions back that a failure may revise
BACKTRACK_BUDGET = 400  # attempts per failure
MAX_ERRORS = 10  # a broken capture otherwise produces hundreds


class ReplayError(Exception):
    """An action the rules reject. `soft` errors (state disagrees but the move is
    legal) trigger backtracking too, and are recorded as a mismatch if nothing fixes them."""

    def __init__(self, message: str, soft: bool = False) -> None:
        super().__init__(message)
        self.soft = soft


@dataclass
class Issue:
    action: int  # index into record.actions
    log_index: int | None
    severity: str  # "error": an action our rules reject; "mismatch": state differs from Colonist; "note"
    message: str

    def __str__(self) -> str:
        where = f"log #{self.log_index}" if self.log_index is not None else "end"
        return f"[{self.severity}] {where}: {self.message}"


@dataclass
class Step:
    seat: int
    move: tuple
    action: int  # index into record.actions, -1 for an inserted turn end
    state: Any  # state after the move


@dataclass
class ReplayResult:
    record: GameRecord
    initial: Any
    steps: list[Step]
    issues: list[Issue]
    hidden_steals: int = 0
    backtracks: int = 0
    dev_guesses: int = 0
    dice: dict[str, Any] = field(default_factory=dict)

    @property
    def final(self):
        return self.steps[-1].state if self.steps else self.initial

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def mismatches(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "mismatch"]

    def summary(self) -> str:
        r = self.record
        s = self.final
        lines = [
            f"{r.path}",
            f"  {len(r.actions)} actions -> {len(self.steps)} engine moves; "
            f"{len(self.errors)} error(s), {len(self.mismatches)} mismatch(es), "
            f"{len([i for i in self.issues if i.severity == 'note'])} note(s)",
            f"  winner: Colonist {_name(r, r.winner)}, engine {_name(r, s.winner)}"
            f"{'' if s.phase == S.OVER else ' (engine game not over)'}",
            f"  hidden steals {self.hidden_steals}, backtracks {self.backtracks}, guessed dev cards {self.dev_guesses}",
        ]
        if self.dice:
            lines.append(f"  dice: {self.dice}")
        for w in r.warnings:
            lines.append(f"  recording: {w}")
        return "\n".join(lines)


def _name(record: GameRecord, seat: int | None) -> str:
    return "none" if seat is None else f"{record.names[seat]} (seat {seat})"


# ---- development cards ---------------------------------------------------------------


def assign_dev_cards(record: GameRecord, issues: list[Issue]) -> tuple[dict[int, int], int]:
    """Card for every buy_dev action (action index -> card), and how many were guessed."""
    owner_turn: list[int] = []
    turn, owner = -1, None
    for a in record.actions:
        if a.kind in TURN_ACTIONS and a.seat is not None and a.seat != owner:
            turn, owner = turn + 1, a.seat
        owner_turn.append(turn)

    cards: dict[int, int] = {}
    pool = Counter({c: n for c, n in enumerate(DEV_DECK)})
    buys: dict[int, list[int]] = {}
    for i, a in enumerate(record.actions):
        if a.kind == "buy_dev":
            buys.setdefault(a.seat, []).append(i)
            if a.data.get("card") is not None:
                cards[i] = a.data["card"]
                pool[cards[i]] -= 1
    used: set[int] = set()
    for i, a in enumerate(record.actions):
        if a.kind != "play_dev" or a.data.get("card") is None:
            continue
        card = a.data["card"]
        options = [b for b in buys.get(a.seat, []) if b not in used and owner_turn[b] < owner_turn[i]]
        known = [b for b in options if cards.get(b) == card]
        hidden = [b for b in options if b not in cards]
        if known:
            used.add(known[0])
        elif hidden:
            cards[hidden[0]] = card
            pool[card] -= 1
            used.add(hidden[0])
        else:
            issues.append(Issue(i, a.index, "note", f"{record.names[a.seat]} played a card with no earlier unplayed buy"))
    guessed = 0
    for seat, idxs in buys.items():
        vp_known = sum(1 for b in idxs if cards.get(b) == VICTORY_POINT)
        vp_needed = record.final_vp_cards.get(seat, 0) - vp_known
        for b in idxs:
            if b in cards:
                continue
            if vp_needed > 0 and pool[VICTORY_POINT] > 0:
                cards[b] = VICTORY_POINT
                vp_needed -= 1
            else:  # never shown: guess a card that is still in the deck, not a VP card
                left = [c for c in (KNIGHT, ROAD_BUILDING, YEAR_OF_PLENTY, MONOPOLY) if pool[c] > 0] or [c for c in range(5) if pool[c] > 0]
                cards[b] = left[0]
                guessed += 1
            pool[cards[b]] -= 1
    return cards, guessed


# ---- the replay ----------------------------------------------------------------------


@dataclass
class _Ctx:
    """Mutable replay bookkeeping, copied at every choice point."""

    pending_discards: dict[int, list[int]] = field(default_factory=dict)
    expected_gains: dict[int, tuple[int, ...]] = field(default_factory=dict)
    consumed: frozenset[int] = frozenset()
    checkpoint: int = 0

    def copy(self) -> _Ctx:
        return _Ctx({k: v[:] for k, v in self.pending_discards.items()}, dict(self.expected_gains), self.consumed,
                    self.checkpoint)


class _Replay:
    def __init__(self, record: GameRecord) -> None:
        self.record = record
        self.issues: list[Issue] = []
        self.dev_cards, self.dev_guesses = assign_dev_cards(record, self.issues)
        self.initial = GAME.new_game(record.settings, 0, board=record.board, first_player=0)
        self.steps: list[Step] = []
        self.steal_points: set[int] = set()
        self.backtracks = 0

    @property
    def errors(self) -> list[Issue]:
        return [x for x in self.issues if x.severity == "error"]

    # -- applying moves --

    def _step(self, s, move, action_i, outcome=None, chance=False):
        seat = GAME.current_player(s)
        try:
            nxt = GAME.apply_chance(s, move, outcome) if chance else GAME.apply(s, move)
        except IllegalMove as e:
            raise ReplayError(f"{_describe(move)} rejected: {e.reason}") from None
        self.steps.append(Step(seat, move, action_i, nxt))
        return nxt

    def _ensure_turn(self, s, seat):
        while s.phase == S.MAIN and s.turn_player != seat:
            s = self._step(s, END, -1)
        if s.turn_player != seat:
            raise ReplayError(f"expected seat {seat}'s turn, engine is in seat {s.turn_player}'s {s.phase} phase")
        return s

    def _flush_discards(self, s, ctx, i):
        while s.phase == S.DISCARD:
            seat = GAME.current_player(s)
            cards = ctx.pending_discards.get(seat)
            if not cards:
                return s
            s = self._step(s, discard(cards.pop(0)), i)
            if not cards:
                del ctx.pending_discards[seat]
        if ctx.pending_discards:
            raise ReplayError(f"discards recorded for seat(s) {sorted(ctx.pending_discards)} the rules don't require")
        return s

    # -- one action --

    def process(self, i: int, s, ctx: _Ctx, pick: int, strict: bool = True):
        """Apply action i. Returns (state, number of choices this action had).
        With strict=False, soft disagreements are recorded instead of raised."""
        a = self.record.actions[i]
        if i in ctx.consumed:
            return s, 1
        kind, seat, d = a.kind, a.seat, a.data
        if kind == "chat":
            if seat is None:
                return s, 1
            text = d["text"][:500]
            s = GAME.say(s, seat, text)
            self.steps.append(Step(seat, ("say", text), i, s))
            return s, 1
        if kind != "discard" and kind not in ("gain", "award", "shortage"):
            s = self._flush_discards(s, ctx, i)
        if kind == "setup_settlement":
            if s.phase != S.SETUP_SETTLEMENT:
                raise ReplayError(f"setup settlement outside setup (engine phase {s.phase})")
            s = self._step(s, settlement(d["where"]), i)
        elif kind == "place_road":
            if s.phase not in (S.SETUP_ROAD, S.ROAD_BUILDING):
                raise ReplayError(f"free road outside setup/Road Building (engine phase {s.phase})")
            s = self._step(s, road(d["where"]), i)
        elif kind == "build":
            s = self._ensure_turn(s, seat)
            make = {"road": road, "settlement": settlement, "city": city}[d["piece"]]
            if d["where"] is None:
                raise ReplayError(f"{d['piece']} with no position in the map diff")
            s = self._step(s, make(d["where"]), i)
        elif kind == "roll":
            s = self._ensure_turn(s, seat)
            if s.phase != S.ROLL:
                raise ReplayError(f"roll in engine phase {s.phase}")
            n_events = len(s.events)
            s = self._step(s, ROLL, i, (d["total"], tuple(d["pair"])), chance=True)
            ctx.expected_gains = {}
            for e in s.events.all()[n_events:]:
                if e[0] == "gain":
                    ctx.expected_gains[e[1]] = e[2]
        elif kind == "discard":
            ctx.pending_discards.setdefault(seat, []).extend(d["cards"])
            s = self._flush_discards(s, ctx, i) if s.phase == S.DISCARD else s
        elif kind == "robber":
            victim, card, used = None, None, None
            for j in range(i + 1, min(i + 8, len(self.record.actions))):
                b = self.record.actions[j]
                if b.kind == "steal":
                    victim, card, used = b.data["victim"], b.data["card"], j
                    break
                if b.kind not in ("award", "gain", "shortage", "chat"):
                    break
            if used is not None:
                ctx.consumed = ctx.consumed | {used}
            if s.phase != S.ROBBER:
                raise ReplayError(f"robber moved in engine phase {s.phase}")
            move = robber(d["hex"], victim)
            if move not in GAME.legal_moves(s):
                raise ReplayError(f"robber move to hex {d['hex']} stealing from {victim} isn't legal here")
            if victim is None:
                return self._step(s, move, i), 1
            if card is not None:
                return self._step(s, move, i, card, chance=True), 1
            outcomes = sorted(GAME.chance_outcomes(s, move), key=lambda o: -o[1])
            self.steal_points.add(i)
            return self._step(s, move, i, outcomes[min(pick, len(outcomes) - 1)][0], chance=True), len(outcomes)
        elif kind == "steal":
            raise ReplayError("steal with no robber move before it")
        elif kind == "buy_dev":
            s = self._ensure_turn(s, seat)
            s = self._step(s, BUY_DEV, i, self.dev_cards[i], chance=True)
        elif kind == "play_dev":
            s = self._ensure_turn(s, seat)
            card = d["card"]
            if card == KNIGHT:
                s = self._step(s, KNIGHT_MOVE, i)
            elif card == MONOPOLY:
                nxt = next((j for j in range(i + 1, min(i + 8, len(self.record.actions)))
                            if self.record.actions[j].kind == "monopoly"), None)
                if nxt is None:
                    raise ReplayError("Monopoly with no result in the log")
                ctx.consumed = ctx.consumed | {nxt}
                r = self.record.actions[nxt].data["resource"]
                s = self._step(s, monopoly(r), i)
                got = s.events.all()[-1]
                want = self.record.actions[nxt].data["amount"]
                if got[0] == "monopoly" and sum(got[3]) != want:
                    message = f"Monopoly on {RESOURCE_NAMES[r]}: Colonist {want}, engine {sum(got[3])}"
                    if strict:
                        raise ReplayError(message, soft=True)
                    self.issues.append(Issue(i, a.index, "mismatch", message))
            elif card == ROAD_BUILDING:
                s = self._step(s, ROAD_BUILDING_MOVE, i)
            elif card == YEAR_OF_PLENTY:
                s = self._step(s, YEAR_OF_PLENTY_MOVE, i)
            else:
                raise ReplayError(f"played development card {card}")
        elif kind == "year_of_plenty":
            for r in d["cards"]:
                s = self._step(s, take(r), i)
        elif kind == "monopoly":
            raise ReplayError("Monopoly result with no Monopoly played")
        elif kind == "bank_trade":
            s = self._ensure_turn(s, seat)
            give = Counter(d["give"])
            rates = trade_rates(s, seat)
            for get in d["get"]:
                r = next((r for r in sorted(give) if give[r] >= rates[r]), None)
                if r is None:
                    raise ReplayError(f"bank trade {dict(give)} doesn't match our rates {rates}")
                give[r] -= rates[r]
                s = self._step(s, maritime(r, get), i)
            if sum(give.values()):
                raise ReplayError(f"bank trade gave {sum(give.values())} card(s) more than our rates use")
        elif kind == "player_trade":
            partner = d["partner"]
            give, get = d["give"], d["get"]
            if s.phase == S.MAIN and s.turn_player not in (seat, partner):
                s = self._ensure_turn(s, seat)
            if s.turn_player == partner:  # the turn player accepted someone else's offer
                seat, partner, give, get = partner, seat, get, give
            s = self._step(s, offer(give, get), i)
            while s.phase == S.TRADE_RESPOND:
                s = self._step(s, ("accept",) if GAME.current_player(s) == partner else ("reject",), i)
            s = self._step(s, confirm(partner), i)
        elif kind == "gain":
            if not d.get("setup"):
                want = ctx.expected_gains.pop(seat, (0,) * 5)
                if tuple(want) != tuple(d["cards"]):
                    self.issues.append(Issue(i, a.index, "mismatch",
                                             f"production for {self.record.names[seat]}: Colonist {_cards(d['cards'])}, engine {_cards(want)}"))
        elif kind == "award":
            pass  # checked through VP at the end; award timing differs (see WORKLOG)
        return s, 1

    def check(self, i: int, s, ctx: _Ctx) -> None:
        """Compare with Colonist's state at every checkpoint reached after action i."""
        cps = self.record.checkpoints
        while ctx.checkpoint < len(cps) and cps[ctx.checkpoint].after_action <= i + 1:
            cp = cps[ctx.checkpoint]
            ctx.checkpoint += 1
            # Skip while the engine is ahead of Colonist: an action applied early by lookahead
            # (a steal folded into the robber move, a Monopoly result) or discards not yet due.
            ahead = any(j > i for j in ctx.consumed)
            if (cp.after_action != i + 1 or ahead or ctx.pending_discards
                    or s.phase in (S.DISCARD, S.YEAR_OF_PLENTY)):
                continue
            a = self.record.actions[i]
            for seat, n in cp.hand_sizes.items():
                if sum(s.hands[seat]) != n:
                    self.issues.append(Issue(i, a.index, "mismatch",
                                             f"{self.record.names[seat]} holds {n} card(s) in Colonist, {sum(s.hands[seat])} in the engine"))
            me = self.record.me
            if me is not None and cp.own_hand is not None and tuple(s.hands[me]) != cp.own_hand:
                self.issues.append(Issue(i, a.index, "mismatch",
                                         f"recorder's hand: Colonist {_cards(cp.own_hand)}, engine {_cards(s.hands[me])}"))

    # -- the main loop, with backtracking over hidden steals --

    def run(self) -> None:
        actions = self.record.actions
        s, ctx = self.initial, _Ctx()
        i = 0
        picks: dict[int, int] = {}
        choices: list[tuple[int, Any, _Ctx, int, int, int]] = []  # (i, state, ctx, steps, issues, n choices)
        while i < len(actions):
            snapshot = (i, s, ctx.copy(), len(self.steps), len(self.issues))
            try:
                s2, n = self.process(i, s, ctx, picks.get(i, 0))
            except ReplayError as err:
                revised = self._backtrack(choices, picks, i)
                if revised is not None:
                    i, s, ctx = revised
                    continue
                # Nothing fixes it. Go back to the failure point; a soft error is applied
                # anyway and recorded, a hard one is reported and the action skipped.
                i0, s, ctx, nsteps, nissues = snapshot
                del self.steps[nsteps:]
                del self.issues[nissues:]
                a = actions[i]
                if err.soft:
                    s, _ = self.process(i, s, ctx, picks.get(i, 0), strict=False)
                    self.check(i, s, ctx)
                    i += 1
                    continue
                self.issues.append(Issue(i, a.index, "error", f"{a.kind} by {_name(self.record, a.seat)}: {err}"))
                if len(self.errors) >= MAX_ERRORS:
                    self.issues.append(Issue(i, a.index, "note", f"stopped after {MAX_ERRORS} errors"))
                    break
                i += 1
                continue
            if n > 1:
                choices.append((i, snapshot[1], snapshot[2], snapshot[3], snapshot[4], n))
            s = s2
            self.check(i, s, ctx)
            i += 1
        self.final_state = s

    def _backtrack(self, choices, picks, fail_i):
        budget = BACKTRACK_BUDGET
        while choices and budget > 0:
            ci, cs, cctx, nsteps, nissues, n = choices[-1]
            if fail_i - ci > BACKTRACK_WINDOW:
                return None
            nxt = picks.get(ci, 0) + 1
            if nxt >= n:
                choices.pop()
                picks.pop(ci, None)
                continue
            picks[ci] = nxt
            for k in [k for k in picks if k > ci]:
                del picks[k]
            choices.pop()
            del self.steps[nsteps:]
            del self.issues[nissues:]
            self.backtracks += 1
            budget -= 1
            return ci, cs, cctx.copy()
        return None


def _cards(c) -> str:
    parts = [f"{n} {RESOURCE_NAMES[r]}" for r, n in enumerate(c) if n]
    return ", ".join(parts) or "nothing"


def _describe(move: tuple) -> str:
    return " ".join(str(x) for x in move)


def dice_check(record: GameRecord) -> dict[str, Any]:
    """Whether the recorded rolls are possible under Colonist-style balanced dice."""
    rolls = [(a.seat, a.data["total"], tuple(a.data["pair"])) for a in record.actions if a.kind == "roll"]
    dice = BalancedDice(record.settings.num_players)
    impossible = 0
    for seat, total, pair in rolls:
        try:
            dice.observe(total, seat, pair)
        except DiceError:
            impossible += 1
            dice = BalancedDice(record.settings.num_players)  # restart the model after an impossible roll
    counts = Counter(t for _, t, _ in rolls)
    return {
        "rolls": len(rolls),
        "impossible_under_balanced": impossible,
        "colonist_diceSetting": record.colonist_settings.get("diceSetting"),
        "sevens": counts.get(7, 0),
    }


def replay(record: GameRecord) -> ReplayResult:
    r = _Replay(record)
    r.run()
    final = r.final_state
    issues = r.issues
    if record.winner is not None and final.winner != record.winner:
        issues.append(Issue(len(record.actions), None, "mismatch",
                            f"winner: Colonist {_name(record, record.winner)}, engine {_name(record, final.winner)}"))
    for seat, vp in record.final_vp.items():
        colonist_total = vp.get("0", 0) + 2 * vp.get("1", 0) + vp.get("2", 0) + 2 * vp.get("3", 0) + 2 * vp.get("4", 0)
        from ..games.catan.rules import total_vp

        ours = total_vp(final, seat)
        if ours != colonist_total:
            issues.append(Issue(len(record.actions), None, "mismatch",
                                f"final points for {record.names[seat]}: Colonist {colonist_total} {vp}, engine {ours}"))
    for lt, n in sorted(record.unknown_log_types.items()):
        issues.append(Issue(len(record.actions), None, "note", f"log type {lt} seen {n}x and ignored (meaning unknown)"))
    return ReplayResult(record, r.initial, r.steps, issues, len(r.steal_points), r.backtracks, r.dev_guesses,
                        dice_check(record))
