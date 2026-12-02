"""Board layouts (docs/RULES.md section 2).

A `Board` is immutable (a NamedTuple of tuples), so every state and view can
share it safely. It holds what never changes during a game: terrain, numbers
and harbors, plus lookup tables derived from them.

Layouts, chosen by `settings.options["board"]`:
- "random" (default): terrain and harbors shuffled; numbers by
  `options["number_layout"]`, "spiral" (default) or "random".
- "beginner": the fixed starting map from the rulebook, for tests and the
  tutorial.

The board has its own RNG stream (seeded from the game seed), so changing how
board generation uses randomness never shifts the dice or the deck.
"""

from __future__ import annotations

import random
from typing import NamedTuple, Sequence

from .constants import (
    BRICK, DESERT, GENERIC, GRAIN, LUMBER, ORE, PORT_TYPES, RED_NUMBERS, SPIRAL_TOKENS, TERRAIN_COUNTS, WOOL,
)
from .topology import (
    COASTAL_EDGES, EDGE_CORNERS, HEX_CORNERS, HEX_COORDS, HEX_ID, HEX_NEIGHBORS, NUM_CORNERS, NUM_HEXES, hex_ring,
)


class Board(NamedTuple):
    hex_terrain: tuple[int, ...]  # per hex: resource 0..4, or DESERT
    hex_number: tuple[int, ...]  # per hex: 2..12, or 0 for the desert
    ports: tuple[tuple[int, int], ...]  # (edge, port type); type 0..4 = 2:1 of that resource, GENERIC = 3:1
    corner_port: tuple[int, ...]  # per corner: port type, or -1
    number_hexes: tuple[tuple[int, ...], ...]  # number -> hexes with that number (index 0..12)
    desert: int  # the robber's starting hex


def make_board(
    hex_terrain: Sequence[int], hex_number: Sequence[int], ports: Sequence[tuple[int, int]], robber: int | None = None
) -> Board:
    """Build a Board from terrain and numbers per hex id and (edge, type) harbors."""
    if len(hex_terrain) != NUM_HEXES or len(hex_number) != NUM_HEXES:
        raise ValueError("need terrain and number for all 19 hexes")
    corner_port = [-1] * NUM_CORNERS
    for edge, kind in ports:
        for c in EDGE_CORNERS[edge]:
            corner_port[c] = kind
    number_hexes = [[] for _ in range(13)]
    for h, n in enumerate(hex_number):
        if n:
            number_hexes[n].append(h)
    deserts = [h for h, t in enumerate(hex_terrain) if t == DESERT]
    if robber is None:
        robber = deserts[0] if deserts else 0
    return Board(
        hex_terrain=tuple(hex_terrain),
        hex_number=tuple(hex_number),
        ports=tuple((e, k) for e, k in ports),
        corner_port=tuple(corner_port),
        number_hexes=tuple(tuple(h) for h in number_hexes),
        desert=robber,
    )


# Harbor slots on the standard frame: 9 of the 30 coastal edges, spaced 3, 3, 4
# around the island. (The printed frame's exact slots vary by edition; Colonist's
# own board positions come from its recordings, see replay/.)
_SLOT_STEPS = (3, 3, 4) * 3
STANDARD_PORT_SLOTS: tuple[int, ...] = tuple(COASTAL_EDGES[sum(_SLOT_STEPS[:i])] for i in range(9))


def has_adjacent_reds(hex_number: Sequence[int]) -> bool:
    for h, n in enumerate(hex_number):
        if n in RED_NUMBERS and any(hex_number[o] in RED_NUMBERS for o in HEX_NEIGHBORS[h]):
            return True
    return False


def _spiral_order(rng: random.Random) -> list[int]:
    """Hexes in spiral order: start at a random corner hex of the outer ring,
    go counter-clockwise round it, then the inner ring, then the centre."""
    outer, inner, centre = hex_ring(2), hex_ring(1), hex_ring(0)
    def is_corner(h: int) -> bool:  # one cube coordinate is 0
        x, y = HEX_COORDS[h]
        return 0 in (x, y, -x - y)

    corner_positions = [i for i, h in enumerate(outer) if is_corner(h)]
    start = rng.choice(corner_positions)  # one of the 6 corner hexes
    outer_order = list(outer[start:] + outer[:start])
    x, y = HEX_COORDS[outer[start]]
    inner_start = inner.index(HEX_ID[(x // 2, y // 2)])  # the inner-ring hex in the same direction
    inner_order = list(inner[inner_start:] + inner[:inner_start])
    return outer_order + inner_order + list(centre)


def _place_numbers(terrain: list[int], layout: str, rng: random.Random) -> list[int]:
    numbers = [0] * NUM_HEXES
    if layout == "spiral":
        tokens = iter(SPIRAL_TOKENS)
        for h in _spiral_order(rng):
            if terrain[h] != DESERT:
                numbers[h] = next(tokens)
        return numbers
    if layout == "random":
        land = [h for h in range(NUM_HEXES) if terrain[h] != DESERT]
        tokens = list(SPIRAL_TOKENS)
        rng.shuffle(tokens)
        for h, n in zip(land, tokens):
            numbers[h] = n
        # Swap a red number with a non-red one until no two reds touch (RULES.md 2).
        for _ in range(10_000):
            bad = [h for h in land if numbers[h] in RED_NUMBERS
                   and any(numbers[o] in RED_NUMBERS for o in HEX_NEIGHBORS[h])]
            if not bad:
                return numbers
            h = rng.choice(bad)
            safe = [o for o in land if numbers[o] not in RED_NUMBERS
                    and not any(numbers[x] in RED_NUMBERS for x in HEX_NEIGHBORS[o] if x != h)]
            o = rng.choice(safe or [x for x in land if numbers[x] not in RED_NUMBERS])
            numbers[h], numbers[o] = numbers[o], numbers[h]
        raise RuntimeError("could not separate red numbers")
    raise ValueError(f"unknown number_layout {layout!r} (known: 'spiral', 'random')")


def random_board(seed: int, number_layout: str = "spiral") -> Board:
    rng = random.Random(f"board:{seed}")
    for _ in range(1000):
        terrain = [t for t, n in TERRAIN_COUNTS.items() for _ in range(n)]
        rng.shuffle(terrain)
        numbers = _place_numbers(terrain, number_layout, rng)
        # Safety net: in 2,000 seeded boards the spiral never put two reds side by
        # side (the desert skip doesn't break the rulebook's sequence), but a
        # board that did would be reshuffled rather than played.
        if not has_adjacent_reds(numbers):
            break
    else:  # pragma: no cover
        raise RuntimeError("no valid board found")
    port_types = list(PORT_TYPES)
    rng.shuffle(port_types)
    return make_board(terrain, numbers, list(zip(STANDARD_PORT_SLOTS, port_types)))


# The rulebook's beginner map, row by row from the top (terrain, number).
_BEGINNER_ROWS = (
    ((ORE, 10), (WOOL, 2), (LUMBER, 9)),
    ((GRAIN, 12), (BRICK, 6), (WOOL, 4), (BRICK, 10)),
    ((GRAIN, 9), (LUMBER, 11), (DESERT, 0), (LUMBER, 3), (ORE, 8)),
    ((LUMBER, 8), (ORE, 3), (GRAIN, 4), (WOOL, 5)),
    ((BRICK, 5), (GRAIN, 6), (WOOL, 11)),
)
# Harbor types on the beginner map's slots (clockwise order not verified
# against the printed frame; see docs/WORKLOG.md).
_BEGINNER_PORTS = (GENERIC, WOOL, GENERIC, GENERIC, BRICK, LUMBER, GENERIC, GRAIN, ORE)


def beginner_board() -> Board:
    terrain = [0] * NUM_HEXES
    numbers = [0] * NUM_HEXES
    for row_index, row in enumerate(_BEGINNER_ROWS):
        y = row_index - 2
        xs = sorted(x for (x, yy) in HEX_COORDS if yy == y)
        for x, (t, n) in zip(xs, row):
            terrain[HEX_ID[(x, y)]] = t
            numbers[HEX_ID[(x, y)]] = n
    return make_board(terrain, numbers, list(zip(STANDARD_PORT_SLOTS, _BEGINNER_PORTS)))


def board_for(settings_options: dict, seed: int) -> Board:
    kind = settings_options.get("board", "random")
    if kind == "beginner":
        return beginner_board()
    if kind == "random":
        return random_board(seed, settings_options.get("number_layout", "spiral"))
    raise ValueError(f"unknown board {kind!r} (known: 'random', 'beginner')")


def hex_corners(h: int) -> tuple[int, ...]:
    return HEX_CORNERS[h]
