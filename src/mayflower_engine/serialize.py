"""JSON for settings, views, moves and events (ARCHITECTURE 5.6).

Generic conversion works for any game: dataclasses and NamedTuples become
objects, tuples become lists, event views become lists of events. Each game can
add readable text through `register_text(game_name, describe_move, describe_event)`.

    to_json(view)                     plain JSON-safe data
    move_to_json(move) / move_from_json(data)
    event_json(event, describe=...)   {"event": [...], "text": "..."}

Moves round-trip exactly: lists come back as tuples, so a move read from JSON
compares equal to the one in legal_moves().
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any, Callable

from .events import EventView
from .settings import GameSettings

_TEXT: dict[str, tuple[Callable, Callable]] = {}


def register_text(game_name: str, describe_move: Callable, describe_event: Callable) -> None:
    _TEXT[game_name] = (describe_move, describe_event)


def text_for(game_name: str) -> tuple[Callable, Callable]:
    """(describe_move, describe_event) for a game; repr() if it has none."""
    if game_name == "catan" and game_name not in _TEXT:
        from .games.catan.text import describe_event, describe_move

        register_text("catan", describe_move, describe_event)
    return _TEXT.get(game_name, (lambda m, *a, **k: repr(m), lambda e, *a, **k: repr(e)))


def to_json(obj: Any) -> Any:
    """JSON-safe copy of `obj` (dicts, lists, numbers, strings, bools, None)."""
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, GameSettings):
        return obj.to_dict()
    if isinstance(obj, EventView):
        return [to_json(e) for e in obj]
    if hasattr(obj, "_asdict"):  # NamedTuple
        return {k: to_json(v) for k, v in obj._asdict().items()}
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_json(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, dict):
        return {str(k): to_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_json(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted(to_json(v) for v in obj)
    if hasattr(obj, "__slots__"):
        return {k: to_json(getattr(obj, k)) for k in obj.__slots__ if hasattr(obj, k)}
    return repr(obj)


def _tuplify(data: Any) -> Any:
    if isinstance(data, list):
        return tuple(_tuplify(v) for v in data)
    return data


def move_to_json(move: Any) -> Any:
    return to_json(move)


def move_from_json(data: Any) -> Any:
    return _tuplify(data)


def event_json(event: tuple, describe: Callable | None = None, **ctx: Any) -> dict:
    return {"event": to_json(event), "text": describe(event, **ctx) if describe else repr(event)}


def dumps(obj: Any, **kwargs: Any) -> str:
    return json.dumps(to_json(obj), **kwargs)
