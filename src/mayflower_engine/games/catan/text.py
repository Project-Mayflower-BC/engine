"""Readable descriptions of Catan moves and events, for the UI and logs.

    describe_move(("road", 41), board)              -> "build a road between wheat 6 and ore 8"
    describe_event(("roll", 2, 8, (3, 5)), board)  -> "Player 3 rolled 8 (3 + 5)"

`names` maps seats to display names (default "Player 1".."Player N"). An
event description is written for a particular viewer: private events are only
in a viewer's log if that viewer may see them, so the text never leaks.
"""

from __future__ import annotations

from typing import Sequence

from .board import Board
from .constants import DESERT, DEV_CARD_NAMES, PORT_NAMES, RESOURCE_NAMES, TERRAIN_NAMES
from .topology import CORNER_HEXES, EDGE_CORNERS, EDGE_HEXES, HEX_COORDS

DEV_LABELS = ("Knight", "Victory Point", "Road Building", "Year of Plenty", "Monopoly")
PIECE_LABELS = {"road": "road", "settlement": "settlement", "city": "city"}


def seat_name(seat: int | None, names: Sequence[str] | None = None) -> str:
    if seat is None or seat < 0:
        return "nobody"
    if names and seat < len(names):
        return names[seat]
    return f"Player {seat + 1}"


def cards(amounts: Sequence[int]) -> str:
    """(1, 0, 0, 2, 0) -> "1 brick, 2 grain"."""
    parts = [f"{n} {RESOURCE_NAMES[r]}" for r, n in enumerate(amounts) if n]
    return ", ".join(parts) if parts else "nothing"


def hex_label(board: Board | None, h: int) -> str:
    if board is None:
        return f"hex {h}"
    t = board.hex_terrain[h]
    if t == DESERT:
        return "the desert"
    return f"{RESOURCE_NAMES[t]} {board.hex_number[h]}"


def corner_label(board: Board | None, c: int) -> str:
    if board is None:
        return f"corner {c}"
    hexes = [hex_label(board, h) for h in sorted(CORNER_HEXES[c], key=lambda h: -_pips(board, h))]
    port = board.corner_port[c]
    where = " / ".join(hexes) if hexes else f"corner {c}"
    return where + (f" ({PORT_NAMES[port]} harbor)" if port >= 0 else "")


def edge_label(board: Board | None, e: int) -> str:
    if board is None:
        return f"edge {e}"
    a, b = EDGE_CORNERS[e]
    shared = [hex_label(board, h) for h in EDGE_HEXES[e]]
    if len(shared) == 2:
        return f"between {shared[0]} and {shared[1]}"
    return f"on the coast by {shared[0]}" if shared else f"edge {e}"


def _pips(board: Board, h: int) -> int:
    n = board.hex_number[h]
    return 6 - abs(7 - n) if n else 0


def describe_move(move: tuple, board: Board | None = None, names: Sequence[str] | None = None) -> str:
    kind = move[0]
    if kind == "settlement":
        return f"build a settlement at {corner_label(board, move[1])}"
    if kind == "city":
        return f"upgrade to a city at {corner_label(board, move[1])}"
    if kind == "road":
        return f"build a road {edge_label(board, move[1])}"
    if kind == "roll":
        return "roll the dice"
    if kind == "discard":
        return f"discard 1 {RESOURCE_NAMES[move[1]]}"
    if kind == "robber":
        target = f" and steal from {seat_name(move[2], names)}" if move[2] is not None else ""
        return f"move the robber to {hex_label(board, move[1])}{target}"
    if kind == "buy_dev":
        return "buy a development card"
    if kind == "knight":
        return "play a Knight"
    if kind == "road_building":
        return "play Road Building"
    if kind == "year_of_plenty":
        return "play Year of Plenty"
    if kind == "monopoly":
        return f"play Monopoly on {RESOURCE_NAMES[move[1]]}"
    if kind == "take":
        return f"take 1 {RESOURCE_NAMES[move[1]]} from the bank"
    if kind == "maritime":
        return f"trade {RESOURCE_NAMES[move[1]]} to the bank for 1 {RESOURCE_NAMES[move[2]]}"
    if kind == "offer":
        return f"offer {cards(move[1])} for {cards(move[2])}"
    if kind == "accept":
        return "accept the offer"
    if kind == "reject":
        return "decline the offer"
    if kind == "counter":
        return f"counter: you give {cards(move[2])}, they give {cards(move[1])}"
    if kind == "confirm":
        return f"trade with {seat_name(move[1], names)}"
    if kind == "take_counter":
        return f"take {seat_name(move[1], names)}'s counter-offer"
    if kind == "say":
        return f'says "{move[1]}"'
    if kind == "cancel":
        return "cancel the offer"
    if kind == "end":
        return "end the turn"
    return repr(move)


def describe_event(event: tuple, board: Board | None = None, names: Sequence[str] | None = None) -> str:
    kind = event[0]
    who = seat_name(event[1], names) if len(event) > 1 and isinstance(event[1], int) else ""
    if kind == "start":
        return f"{seat_name(event[1], names)} places first"
    if kind == "build":
        _, _, piece, where, paid = event
        place = edge_label(board, where) if piece == "road" else "at " + corner_label(board, where)
        if piece == "city":
            verb = "upgraded to a city"
        else:
            verb = f"{'built' if paid else 'placed'} a {PIECE_LABELS[piece]}"
        return f"{who} {verb} {place}"
    if kind == "gain":
        _, _, amounts, source = event
        src = {"setup": " (starting resources)", "roll": ""}.get(source, f" ({source})")
        return f"{who} received {cards(amounts)}{src}"
    if kind == "shortage":
        return f"the bank ran short of {RESOURCE_NAMES[event[1]]}"
    if kind == "roll":
        _, _, total, pair = event
        return f"{who} rolled {total} ({pair[0]} + {pair[1]})"
    if kind == "discard":
        return f"{who} discarded 1 {RESOURCE_NAMES[event[2]]}"
    if kind == "robber":
        _, _, h, victim = event
        target = f" and stole from {seat_name(victim, names)}" if victim is not None else ""
        return f"{who} moved the robber to {hex_label(board, h)}{target}"
    if kind == "stolen":
        _, thief, victim, r = event
        return f"{seat_name(thief, names)} took 1 {RESOURCE_NAMES[r]} from {seat_name(victim, names)}"
    if kind == "buy_dev":
        return f"{who} bought a development card"
    if kind == "drew":
        return f"{who} drew a {DEV_LABELS[event[2]]}"
    if kind == "play_dev":
        return f"{who} played {DEV_LABELS[event[2]]}"
    if kind == "take":
        return f"{who} took 1 {RESOURCE_NAMES[event[2]]} (Year of Plenty)"
    if kind == "monopoly":
        _, _, r, amounts = event
        return f"{who} took {sum(amounts)} {RESOURCE_NAMES[r]} with Monopoly"
    if kind == "maritime":
        _, _, give, rate, get = event
        return f"{who} traded {rate} {RESOURCE_NAMES[give]} to the bank for 1 {RESOURCE_NAMES[get]}"
    if kind == "offer":
        return f"{who} offered {cards(event[2])} for {cards(event[3])}"
    if kind == "accept":
        return f"{who} accepted"
    if kind == "reject":
        return f"{who} declined"
    if kind == "counter":
        return f"{who} countered: they give {cards(event[3])} for {cards(event[2])}"
    if kind == "take_counter":
        return f"{who} took {seat_name(event[2], names)}'s counter-offer"
    if kind == "chat":
        return f'{who}: "{event[4]}"'
    if kind == "trade":
        _, a, b, give, get = event
        return f"{seat_name(a, names)} gave {cards(give)} to {seat_name(b, names)} for {cards(get)}"
    if kind == "cancel":
        return f"{who} cancelled the offer"
    if kind == "longest_road":
        _, holder, length = event
        if holder is None:
            return "Longest Road is set aside"
        return f"{seat_name(holder, names)} takes Longest Road ({length})"
    if kind == "largest_army":
        return f"{who} takes Largest Army ({event[2]} knights)"
    if kind == "turn":
        return f"{who}'s turn"
    if kind == "end_turn":
        return f"{who} ended the turn"
    if kind == "win":
        _, _, vp, vp_cards = event
        extra = f", including {vp_cards} Victory Point card{'s' * (vp_cards != 1)}" if vp_cards else ""
        return f"{who} wins with {vp} points{extra}"
    if kind == "game_over":
        return f"game over ({event[2]})"
    return repr(event)


def describe_hex(board: Board, h: int) -> dict:
    x, y = HEX_COORDS[h]
    t = board.hex_terrain[h]
    return {"id": h, "x": x, "y": y, "terrain": TERRAIN_NAMES[t], "resource": None if t == DESERT else RESOURCE_NAMES[t],
            "number": board.hex_number[h] or None}


__all__ = ["DEV_LABELS", "DEV_CARD_NAMES", "cards", "corner_label", "describe_event", "describe_hex", "describe_move",
           "edge_label", "hex_label", "seat_name"]
