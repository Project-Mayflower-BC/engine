"""Catan JSON: the board with its geometry, and views with readable events.

`board_json` gives everything a renderer needs to draw the board without
knowing the topology: hex centres, corner and edge positions (unit-radius
pointy-top hexes, y downwards), terrain, numbers and harbors.
"""

from __future__ import annotations

from typing import Sequence

from ...serialize import event_json, move_to_json, to_json
from .board import Board
from .constants import DESERT, PORT_NAMES, RESOURCE_NAMES
from .rules import CatanGame
from .state import CatanView
from .text import describe_event, describe_move
from .topology import CORNER_COORDS, EDGE_CORNERS, HEX_COORDS, corner_point, hex_center


def board_json(board: Board) -> dict:
    hexes = []
    for h, (x, y) in enumerate(HEX_COORDS):
        cx, cy = hex_center(x, y)
        t = board.hex_terrain[h]
        hexes.append({
            "id": h, "q": x, "r": y, "cx": round(cx, 4), "cy": round(cy, 4),
            "resource": None if t == DESERT else RESOURCE_NAMES[t], "number": board.hex_number[h] or None,
        })
    corners = []
    for c, coord in enumerate(CORNER_COORDS):
        px, py = corner_point(coord)
        corners.append({"id": c, "x": round(px, 4), "y": round(py, 4), "port": board.corner_port[c]})
    edges = [{"id": e, "a": a, "b": b} for e, (a, b) in enumerate(EDGE_CORNERS)]
    ports = [{"edge": e, "type": k, "label": PORT_NAMES[k]} for e, k in board.ports]
    return {"hexes": hexes, "corners": corners, "edges": edges, "ports": ports, "desert": board.desert}


def view_json(view: CatanView, names: Sequence[str] | None = None, legal: Sequence[tuple] | None = None) -> dict:
    """A view as JSON. Events carry readable text written for this viewer."""
    data = to_json(view)
    data.pop("board", None)
    data.pop("dice", None)
    data["events"] = [event_json(e, describe_event, board=view.board, names=names) for e in view.events]
    if legal is not None:
        data["legal_moves"] = [
            {"move": move_to_json(m), "text": describe_move(m, view.board, names)} for m in legal
        ]
    return data


def legal_moves_json(game: CatanGame, state, names: Sequence[str] | None = None) -> list[dict]:
    return [{"move": move_to_json(m), "text": describe_move(m, state.board, names)} for m in game.legal_moves(state)]
