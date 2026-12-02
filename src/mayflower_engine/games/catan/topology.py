"""Board geometry of the base game: 19 hexes, 54 corners, 72 edges.

Coordinates follow Colonist's wire format (collector/PROTOCOL.md), so the
replay loader can map pieces by arithmetic instead of hand-written tables:

- A hex is an axial pair (x, y). The land hexes are those with
  |x|, |y|, |x + y| <= 2. Pointy-top projection: screen_x = sqrt(3) * (x + y/2),
  screen_y = 1.5 * y (y grows downwards), for unit-radius hexes.
- A corner is (x, y, z): z = 0 is the north corner of hex (x, y), z = 1 the
  south corner. Every corner of the board is the N or S corner of exactly one
  hex of the infinite grid (often one off the board).
- An edge is (x, y, z): z = 0, 1, 2 are the NW, W and SW sides of hex (x, y).

Integer ids are assigned in reading order (top to bottom, then left to right)
and never change; rules code and the action codec use the ids only.
"""

from __future__ import annotations

import math

SQRT3 = math.sqrt(3.0)

# ---- hexes ---------------------------------------------------------------------

HEX_COORDS: tuple[tuple[int, int], ...] = tuple(
    sorted(
        ((x, y) for x in range(-2, 3) for y in range(-2, 3) if abs(x + y) <= 2),
        key=lambda h: (h[1], h[0]),
    )
)
NUM_HEXES = len(HEX_COORDS)
HEX_ID = {h: i for i, h in enumerate(HEX_COORDS)}


def hex_center(x: float, y: float) -> tuple[float, float]:
    return SQRT3 * (x + y / 2.0), 1.5 * y


def _hex_corner_coords(x: int, y: int) -> tuple[tuple[int, int, int], ...]:
    """The 6 corners of hex (x, y) clockwise from north: N, NE, SE, S, SW, NW."""
    return ((x, y, 0), (x + 1, y - 1, 1), (x, y + 1, 0), (x, y, 1), (x - 1, y + 1, 0), (x, y - 1, 1))


def corner_point(c: tuple[int, int, int]) -> tuple[float, float]:
    cx, cy = hex_center(c[0], c[1])
    return (cx, cy - 1.0) if c[2] == 0 else (cx, cy + 1.0)


# ---- corners -------------------------------------------------------------------

_corner_set = {c for h in HEX_COORDS for c in _hex_corner_coords(*h)}
CORNER_COORDS: tuple[tuple[int, int, int], ...] = tuple(
    sorted(_corner_set, key=lambda c: (round(corner_point(c)[1], 6), round(corner_point(c)[0], 6)))
)
NUM_CORNERS = len(CORNER_COORDS)
CORNER_ID = {c: i for i, c in enumerate(CORNER_COORDS)}

HEX_CORNERS: tuple[tuple[int, ...], ...] = tuple(
    tuple(CORNER_ID[c] for c in _hex_corner_coords(*h)) for h in HEX_COORDS
)

# ---- edges ---------------------------------------------------------------------


def _edge_colonist_coord(x: int, y: int, side: int) -> tuple[int, int, int]:
    """Colonist (x, y, z) of side `side` of hex (x, y). Sides clockwise from the
    north corner: 0 = NE (N-NE), 1 = E, 2 = SE, 3 = SW, 4 = W, 5 = NW."""
    return {
        0: (x + 1, y - 1, 2),  # NE side = SW side of the hex up-right
        1: (x + 1, y, 1),  # E side = W side of the hex to the right
        2: (x, y + 1, 0),  # SE side = NW side of the hex down-right
        3: (x, y, 2),
        4: (x, y, 1),
        5: (x, y, 0),
    }[side]


_edges: dict[tuple[int, int, int], tuple[int, int]] = {}
for _h in HEX_COORDS:
    _cs = _hex_corner_coords(*_h)
    for _side in range(6):
        _a, _b = CORNER_ID[_cs[_side]], CORNER_ID[_cs[(_side + 1) % 6]]
        _edges[_edge_colonist_coord(*_h, _side)] = (min(_a, _b), max(_a, _b))


def _edge_mid(pair: tuple[int, int]) -> tuple[float, float]:
    (ax, ay), (bx, by) = corner_point(CORNER_COORDS[pair[0]]), corner_point(CORNER_COORDS[pair[1]])
    return (ax + bx) / 2.0, (ay + by) / 2.0


EDGE_COORDS: tuple[tuple[int, int, int], ...] = tuple(
    sorted(_edges, key=lambda e: (round(_edge_mid(_edges[e])[1], 6), round(_edge_mid(_edges[e])[0], 6)))
)
NUM_EDGES = len(EDGE_COORDS)
EDGE_ID = {e: i for i, e in enumerate(EDGE_COORDS)}
EDGE_CORNERS: tuple[tuple[int, int], ...] = tuple(_edges[e] for e in EDGE_COORDS)

# ---- adjacency -----------------------------------------------------------------

CORNER_HEXES: tuple[tuple[int, ...], ...] = tuple(
    tuple(h for h in range(NUM_HEXES) if c in HEX_CORNERS[h]) for c in range(NUM_CORNERS)
)
CORNER_EDGES: tuple[tuple[int, ...], ...] = tuple(
    tuple(e for e in range(NUM_EDGES) if c in EDGE_CORNERS[e]) for c in range(NUM_CORNERS)
)
CORNER_NEIGHBORS: tuple[tuple[int, ...], ...] = tuple(
    tuple(EDGE_CORNERS[e][1] if EDGE_CORNERS[e][0] == c else EDGE_CORNERS[e][0] for e in CORNER_EDGES[c])
    for c in range(NUM_CORNERS)
)
HEX_NEIGHBORS: tuple[tuple[int, ...], ...] = tuple(
    tuple(
        HEX_ID[(x + dx, y + dy)]
        for dx, dy in ((1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1))
        if (x + dx, y + dy) in HEX_ID
    )
    for x, y in HEX_COORDS
)
EDGE_HEXES: tuple[tuple[int, ...], ...] = tuple(
    tuple(h for h in CORNER_HEXES[a] if h in CORNER_HEXES[b]) for a, b in EDGE_CORNERS
)

# Coastal edges (one land hex), in counter-clockwise order around the island
# starting from the edge nearest east. Harbors sit on these.
COASTAL_EDGES: tuple[int, ...] = tuple(
    sorted(
        (e for e in range(NUM_EDGES) if len(EDGE_HEXES[e]) == 1),
        key=lambda e: (math.atan2(-_edge_mid(EDGE_CORNERS[e])[1], _edge_mid(EDGE_CORNERS[e])[0])) % (2 * math.pi),
    )
)


def hex_ring(radius: int) -> tuple[int, ...]:
    """Hex ids at `radius` from the centre, counter-clockwise from the east."""
    ring = [i for i, (x, y) in enumerate(HEX_COORDS) if max(abs(x), abs(y), abs(x + y)) == radius]

    def angle(i: int) -> float:
        cx, cy = hex_center(*HEX_COORDS[i])
        return math.atan2(-cy, cx) % (2 * math.pi)

    return tuple(sorted(ring, key=angle)) if radius else tuple(ring)


def edge_between(a: int, b: int) -> int | None:
    for e in CORNER_EDGES[a]:
        if b in EDGE_CORNERS[e]:
            return e
    return None


assert NUM_HEXES == 19 and NUM_CORNERS == 54 and NUM_EDGES == 72, (NUM_HEXES, NUM_CORNERS, NUM_EDGES)
assert len(COASTAL_EDGES) == 30
