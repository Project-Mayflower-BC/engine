"""Frames: one shared format for scrubbing through any Catan game.

A recording (replayed through the rules) and a simulated game both become

    {"title", "source", "names", "seats", "board", "settings", "perspective",
     "frames": [frame, ...], "issues": [...], "summary"}

where frame 0 is the empty board and frame k is the state after move k:

    {"seat", "move", "text", "phase", "turn", "turn_player", "current",
     "corner_owner", "corner_level", "edge_owner", "robber", "rolled",
     "players": [{"cards", "hand" or null, "range" or null, "dev", "vp", "public_vp",
                  "knights", "road", "roads_left", ...}],
     "longest_road", "largest_army", "bank", "events": [{"kind", "text"}, ...], "winner"}

`perspective` decides what the frames show. For a recording it is the
recording player: their hand is exact, opponents' hands are a count plus the
range the belief tracker allows (the replay's own guesses about hidden steals
are never shown as fact). For a simulation it is None: every hand is shown.
"""

from __future__ import annotations

from typing import Any, Sequence

from ..games.catan.belief import tracker_for
from ..games.catan.constants import RESOURCE_NAMES, VICTORY_POINT
from ..games.catan.jsonio import board_json
from ..games.catan.rules import CatanGame, public_vp, total_vp
from ..games.catan.text import describe_event, describe_move, seat_name

GAME = CatanGame()


def _frame(state, prev_events: int, seat: int | None, move: tuple | None, names: Sequence[str],
           perspective: int | None) -> dict:
    n = state.settings.num_players
    log = state.events.all() if perspective is None else state.events.view(perspective)
    tracker = None
    if perspective is not None:
        tracker = tracker_for(GAME.view_for(state, perspective))
    players = []
    for p in range(n):
        known = perspective is None or p == perspective
        info: dict[str, Any] = {
            "cards": sum(state.hands[p]),
            "hand": list(state.hands[p]) if known else None,
            "range": None,
            "dev": sum(state.dev_hands[p]),
            "dev_hand": list(state.dev_hands[p]) if known else None,
            "public_vp": public_vp(state, p),
            "vp": total_vp(state, p) if known or state.phase == "over" else None,
            "vp_cards": state.dev_hands[p][VICTORY_POINT] if known else None,
            "knights": state.knights[p],
            "road": state.road_length[p],
            "roads_left": state.roads_left[p],
            "settlements_left": state.settlements_left[p],
            "cities_left": state.cities_left[p],
        }
        if not known and tracker is not None:
            info["range"] = [list(r) for r in tracker.hand_range(p)]
        players.append(info)
    events = [{"kind": e[0], "text": describe_event(e, state.board, names)} for e in log[prev_events:]]
    return {
        "seat": seat,
        "move": list(move) if move else None,
        "text": f"{seat_name(seat, names)}: {describe_move(move, state.board, names)}" if move else "Start",
        "phase": state.phase,
        "turn": state.turn,
        "turn_player": state.turn_player,
        "current": GAME.current_player(state),
        "corner_owner": list(state.corner_owner),
        "corner_level": list(state.corner_level),
        "edge_owner": list(state.edge_owner),
        "robber": state.robber,
        "rolled": list(state.rolled) if state.rolled else None,
        "players": players,
        "longest_road": state.longest_road,
        "largest_army": state.largest_army,
        "bank": None if state.settings.hide_bank_cards and perspective is not None else list(state.bank),
        "dev_deck": sum(state.dev_deck),
        "events": events,
        "winner": state.winner,
    }, len(log)


def build(states: Sequence, moves: Sequence[tuple[int, tuple] | None], names: Sequence[str],
          perspective: int | None, title: str, source: str) -> dict:
    """`states[0]` is the start; states[k] follows moves[k - 1] = (seat, move)."""
    frames = []
    seen = 0
    for k, state in enumerate(states):
        seat, move = (None, None) if k == 0 else moves[k - 1]
        frame, seen = _frame(state, seen, seat, move, names, perspective)
        frames.append(frame)
    first = states[0]
    return {
        "title": title,
        "source": source,
        "names": list(names),
        "perspective": perspective,
        "resources": list(RESOURCE_NAMES),
        "board": board_json(first.board),
        "settings": first.settings.to_dict(),
        "frames": frames,
        "issues": [],
        "summary": "",
    }


def from_moves(settings, seed: int, moves: Sequence[tuple[int, tuple]], names: Sequence[str] | None = None,
               title: str = "Simulated game") -> dict:
    """Frames for an engine game, by replaying its move list from (settings, seed)."""
    state = GAME.new_game(settings, seed)
    states = [state]
    for _, move in moves:
        state = GAME.apply(state, move)
        states.append(state)
    names = list(names or [seat_name(p) for p in range(settings.num_players)])
    data = build(states, list(moves), names, None, title, "simulation")
    w = states[-1].winner
    data["summary"] = f"seed {seed}: {len(moves)} moves, " + (
        f"{names[w]} wins" if w is not None else "no winner (turn limit)")
    return data


def from_replay(result) -> dict:
    """Frames for a replayed recording, from the recording player's point of view."""
    record = result.record
    states = [result.initial] + [st.state for st in result.steps]
    moves = [(st.seat, st.move) for st in result.steps]
    names = list(record.names)
    title = record.path.replace("\\", "/").rsplit("/", 1)[-1]
    data = build(states, moves, names, record.me, title, "recording")
    # Map each issue to the first frame produced by its action (or the last frame).
    first_frame: dict[int, int] = {}
    for k, st in enumerate(result.steps, start=1):
        first_frame.setdefault(st.action, k)
    for issue in result.issues:
        frame = first_frame.get(issue.action)
        if frame is None:
            later = [f for a, f in first_frame.items() if a > issue.action]
            frame = min(later) if later else len(states) - 1
        data["issues"].append({"frame": frame, "severity": issue.severity, "text": str(issue)})
    data["summary"] = result.summary()
    return data
