"""Reusable checks that any rules module must pass (FR-04, FR-05, 2.7).

Call these from a game's own test file, e.g.

    def test_conformance():
        run_all(CatanGame(), GameSettings.standard())
"""

from __future__ import annotations

import copy
import gc
import pickle
import random
from typing import Any, Iterable

from ..bots import RandomBot
from ..game import Game, IllegalMove
from ..runner import play_game
from ..settings import GameSettings


def check_random_games(game: Game, settings: GameSettings, n_games: int = 200, seed: int = 0, max_moves: int = 100_000) -> None:
    """Random games finish; every listed move applies; apply() never mutates
    its input; legal moves are non-empty and deterministic until the end."""
    for g in range(seed, seed + n_games):
        state = game.new_game(settings, g)
        rng = random.Random(g)
        for i in range(max_moves):
            if game.is_terminal(state):
                break
            seat = game.current_player(state)
            assert seat is not None and 0 <= seat < settings.num_players, f"seed {g}: bad current_player {seat}"
            legal = list(game.legal_moves(state))
            assert legal, f"seed {g}: no legal moves in a non-terminal state"
            assert legal == list(game.legal_moves(state)), f"seed {g}: legal_moves is not deterministic"
            move = rng.choice(legal)
            if (g + i) % 3:  # the mutation check pickles the state; sample it
                state = game.apply(state, move)
                continue
            before = pickle.dumps(state)
            nxt = game.apply(state, move)
            assert pickle.dumps(state) == before, f"seed {g}: apply() mutated its input state ({move!r})"
            state = nxt
        else:
            raise AssertionError(f"seed {g}: game did not end within {max_moves} moves")
        w = game.winner(state)
        assert w is None or 0 <= w < settings.num_players
        assert len(game.returns(state)) == settings.num_players


def check_determinism(game: Game, settings: GameSettings, seeds: Iterable[int] = range(20)) -> None:
    """Same seed, same bots -> identical game."""
    for s in seeds:
        a = play_game(game, [RandomBot() for _ in range(settings.num_players)], settings, s)
        b = play_game(game, [RandomBot() for _ in range(settings.num_players)], settings, s)
        assert a.moves == b.moves and a.winner == b.winner, f"seed {s}: replay diverged"


def check_copy(game: Game, settings: GameSettings, n_games: int = 20, seed: int = 0) -> None:
    """copy() is independent of the original, including its RNG."""
    for g in range(seed, seed + n_games):
        state = game.new_game(settings, g)
        rng = random.Random(g)
        while not game.is_terminal(state):
            twin = game.copy(state)
            move = rng.choice(list(game.legal_moves(state)))
            a, b = game.apply(state, move), game.apply(twin, move)
            assert pickle.dumps(a) == pickle.dumps(b), f"seed {g}: copy() diverged after {move!r}"
            state = a


_IMMUTABLE_LEAVES = (type, str, bytes, int, float, bool, complex, range)
_IMMUTABLE_CONTAINERS = (tuple, frozenset)


def _reachable_ids(root: Any, limit: int = 200_000) -> set[int]:
    """ids of the mutable objects reachable from root. Immutable containers
    are walked through but not reported (sharing them is harmless), and
    objects marked _isolation_safe (e.g. EventView) are not descended into."""
    visited: set[int] = set()
    mutable: set[int] = set()
    stack = [root]
    while stack and len(visited) < limit:
        obj = stack.pop()
        if obj is None or id(obj) in visited or isinstance(obj, _IMMUTABLE_LEAVES):
            continue
        visited.add(id(obj))
        if not isinstance(obj, _IMMUTABLE_CONTAINERS):
            mutable.add(id(obj))
        if getattr(type(obj), "_isolation_safe", False):
            continue
        stack.extend(gc.get_referents(obj))
    return mutable


def check_view_isolation(game: Game, settings: GameSettings, n_games: int = 20, seed: int = 0, every: int = 7) -> None:
    """A view never shares a mutable object with the state (FR-05), and a
    view taken earlier doesn't change when the game moves on. Checked on
    every `every`-th state to keep it fast on long games.

    This catches leaks by reference. Which fields are hidden is game-specific;
    test that in the rules module's own tests (e.g. opponents' resources)."""
    for g in range(seed, seed + n_games):
        state = game.new_game(settings, g)
        rng = random.Random(g)
        step = 0
        while not game.is_terminal(state):
            step += 1
            if step % every:
                state = game.apply(state, rng.choice(list(game.legal_moves(state))))
                continue
            shared_ok = {id(state.settings)} | _reachable_ids(state.settings) if hasattr(state, "settings") else set()
            state_ids = _reachable_ids(state) - shared_ok
            for seat in range(settings.num_players):
                view = game.view_for(state, seat)
                leaked = (_reachable_ids(view) - shared_ok) & state_ids
                assert not leaked, f"seed {g}: view for seat {seat} shares {len(leaked)} object(s) with the state"
            view = game.view_for(state, game.current_player(state))
            snapshot = pickle.dumps(view)
            state = game.apply(state, rng.choice(list(game.legal_moves(state))))
            assert pickle.dumps(view) == snapshot, f"seed {g}: an old view changed after apply()"


def check_event_log(game: Game, settings: GameSettings, n_games: int = 20, seed: int = 0, every: int = 7) -> None:
    """Every view has an `events` sequence; each seat's log only grows, and
    never rewrites what that seat has already seen."""
    for g in range(seed, seed + n_games):
        state = game.new_game(settings, g)
        rng = random.Random(g)
        seen = [list(game.view_for(state, s).events) for s in range(settings.num_players)]
        step = 0
        while not game.is_terminal(state):
            state = game.apply(state, rng.choice(list(game.legal_moves(state))))
            step += 1
            if step % every and not game.is_terminal(state):
                continue
            for s in range(settings.num_players):
                events = game.view_for(state, s).events
                assert len(events) >= len(seen[s]), f"seed {g}: seat {s}'s event log shrank"
                assert list(events[: len(seen[s])]) == seen[s], f"seed {g}: seat {s}'s past events changed"
                seen[s].extend(events[len(seen[s]) :])


def check_determinize(game: Game, settings: GameSettings, n_games: int = 20, seed: int = 0) -> None:
    """determinize(view) gives a state with the same view and the same legal moves."""
    for g in range(seed, seed + n_games):
        state = game.new_game(settings, g)
        rng = random.Random(g)
        while not game.is_terminal(state):
            seat = game.current_player(state)
            view = game.view_for(state, seat)
            sample = game.determinize(view, rng)
            assert pickle.dumps(game.view_for(sample, seat)) == pickle.dumps(view), f"seed {g}: determinized view differs"
            assert list(game.legal_moves(sample)) == list(game.legal_moves(state)), f"seed {g}: legal moves depend on hidden data"
            state = game.apply(state, rng.choice(list(game.legal_moves(state))))


def _without_rng(state: Any) -> bytes:
    """Pickled state with its RNG blanked, for comparing states that drew different random numbers."""
    if hasattr(state, "rng"):
        state = copy.copy(state)
        state.rng = None
    return pickle.dumps(state)


def check_chance(game: Game, settings: GameSettings, n_games: int = 20, seed: int = 0, every: int = 2) -> bool:
    """chance_outcomes / apply_chance follow the contract in game.py: outcomes
    are distinct with probabilities > 0 summing to 1; apply_chance is pure,
    deterministic, leaves the RNG alone and rejects unlisted outcomes; and
    apply() always lands on one of the listed outcomes.

    Returns False without checking if the game doesn't implement chance outcomes.
    Whether the sampled frequencies match the probabilities is game-specific
    (the RNG lives in the state); test that in the rules module's own tests."""
    for g in range(seed, seed + n_games):
        state = game.new_game(settings, g)
        rng = random.Random(g)
        step = 0
        while not game.is_terminal(state):
            move = rng.choice(list(game.legal_moves(state)))
            step += 1
            if step % every:
                state = game.apply(state, move)
                continue
            try:
                outcomes = list(game.chance_outcomes(state, move))
            except NotImplementedError:
                return False
            keys = [o for o, _ in outcomes]
            assert outcomes and len(set(keys)) == len(keys), f"seed {g}: outcomes for {move!r} empty or repeated"
            assert all(p > 0 for _, p in outcomes), f"seed {g}: a listed outcome of {move!r} has probability <= 0"
            assert abs(sum(p for _, p in outcomes) - 1.0) < 1e-9, f"seed {g}: outcome odds for {move!r} don't sum to 1"
            before = pickle.dumps(state)
            children = {}
            for o in keys:
                child = game.apply_chance(state, move, o)
                if hasattr(state, "rng"):
                    assert child.rng.getstate() == state.rng.getstate(), f"seed {g}: apply_chance advanced the RNG"
                children[_without_rng(child)] = o
            assert pickle.dumps(state) == before, f"seed {g}: apply_chance mutated its input state ({move!r})"
            again = _without_rng(game.apply_chance(state, move, keys[0]))
            assert children.get(again, object()) == keys[0], f"seed {g}: apply_chance is not deterministic ({move!r})"
            try:
                game.apply_chance(state, move, ("not", "an", "outcome"))
            except IllegalMove:
                pass
            else:
                raise AssertionError(f"seed {g}: apply_chance accepted an unlisted outcome for {move!r}")
            nxt = game.apply(state, move)
            assert _without_rng(nxt) in children, f"seed {g}: apply({move!r}) matched no listed chance outcome"
            state = nxt
    return True


def check_rejects(game: Game, settings: GameSettings, bad_moves: Iterable[Any], n_games: int = 20, seed: int = 0) -> None:
    """Moves that aren't currently legal raise IllegalMove (never apply silently)."""
    bad_moves = list(bad_moves)
    for g in range(seed, seed + n_games):
        state = game.new_game(settings, g)
        rng = random.Random(g)
        step = 0
        while not game.is_terminal(state):
            legal = list(game.legal_moves(state))
            step += 1
            for move in bad_moves if step % 3 == 0 else ():
                if move in legal:
                    continue
                try:
                    game.apply(state, move)
                except IllegalMove:
                    pass
                else:
                    raise AssertionError(f"seed {g}: illegal move {move!r} was accepted")
            state = game.apply(state, rng.choice(legal))


def run_all(
    game: Game, settings: GameSettings, bad_moves: Iterable[Any] = (), determinize: bool = True, n_games: int = 20
) -> None:
    """All checks. check_random_games runs 5x n_games since it's the cheapest."""
    check_random_games(game, settings, n_games=5 * n_games)
    check_determinism(game, settings, seeds=range(n_games))
    check_copy(game, settings, n_games=n_games)
    check_view_isolation(game, settings, n_games=n_games)
    check_event_log(game, settings, n_games=n_games)
    if determinize:
        check_determinize(game, settings, n_games=n_games)
    check_chance(game, settings, n_games=n_games)  # no-op for games without chance outcomes
    if bad_moves:
        check_rejects(game, settings, bad_moves, n_games=n_games)
