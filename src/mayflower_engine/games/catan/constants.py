"""Catan base-game data tables (docs/RULES.md section 1).

Rules code reads these tables instead of hard-coding numbers, so a variant is
mostly a different table plus settings.
"""

from __future__ import annotations

from .devcards import DEV_CARD_NAMES, DEV_DECK, KNIGHT, MONOPOLY, ROAD_BUILDING, VICTORY_POINT, YEAR_OF_PLENTY

BRICK, LUMBER, WOOL, GRAIN, ORE = range(5)
RESOURCES = (BRICK, LUMBER, WOOL, GRAIN, ORE)
RESOURCE_NAMES = ("brick", "lumber", "wool", "grain", "ore")
# Colonist's names, for the loader and the UI.
COLONIST_RESOURCE_NAMES = ("brick", "wood", "sheep", "wheat", "ore")
DESERT = 5
TERRAIN_NAMES = ("hills", "forest", "pasture", "fields", "mountains", "desert")

BANK_SIZE = 19  # cards of each resource

# Costs as (brick, lumber, wool, grain, ore).
ROAD_COST = (1, 1, 0, 0, 0)
SETTLEMENT_COST = (1, 1, 1, 1, 0)
CITY_COST = (0, 0, 0, 2, 3)
DEV_CARD_COST = (0, 0, 1, 1, 1)

MAX_ROADS = 15
MAX_SETTLEMENTS = 5
MAX_CITIES = 4

LONGEST_ROAD_MIN = 5
LARGEST_ARMY_MIN = 3
AWARD_VP = 2

# Terrain hexes of the base game: resource -> count (plus one desert).
TERRAIN_COUNTS = {BRICK: 3, LUMBER: 4, WOOL: 4, GRAIN: 4, ORE: 3, DESERT: 1}

# Number tokens A..R in the order the rulebook's spiral places them.
SPIRAL_TOKENS = (5, 2, 6, 3, 8, 10, 9, 12, 11, 4, 8, 10, 9, 4, 5, 6, 3, 11)
RED_NUMBERS = (6, 8)

# Harbors: 0..4 are the 2:1 harbor of that resource, GENERIC is 3:1.
GENERIC = 5
PORT_NAMES = ("brick 2:1", "lumber 2:1", "wool 2:1", "grain 2:1", "ore 2:1", "3:1")
PORT_TYPES = (BRICK, LUMBER, WOOL, GRAIN, ORE, GENERIC, GENERIC, GENERIC, GENERIC)

# Engine limit on cards per side of a player trade (not a rule; RULES.md section 7).
# 5 covers 1:1 up to 5-for-1 dumps (Caleb, 2026-11-12); replays lift it to 19.
DEFAULT_MAX_TRADE_CARDS_PER_SIDE = 5

__all__ = [
    "AWARD_VP", "BANK_SIZE", "BRICK", "CITY_COST", "COLONIST_RESOURCE_NAMES", "DEFAULT_MAX_TRADE_CARDS_PER_SIDE",
    "DESERT", "DEV_CARD_COST", "DEV_CARD_NAMES", "DEV_DECK", "GENERIC", "GRAIN", "KNIGHT", "LARGEST_ARMY_MIN",
    "LONGEST_ROAD_MIN", "LUMBER", "MAX_CITIES", "MAX_ROADS", "MAX_SETTLEMENTS", "MONOPOLY", "ORE", "PORT_NAMES",
    "PORT_TYPES", "RED_NUMBERS", "RESOURCES", "RESOURCE_NAMES", "ROAD_BUILDING", "ROAD_COST", "SETTLEMENT_COST",
    "SPIRAL_TOKENS", "TERRAIN_COUNTS", "TERRAIN_NAMES", "VICTORY_POINT", "WOOL", "YEAR_OF_PLENTY",
]
