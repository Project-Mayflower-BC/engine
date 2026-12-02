"""Catan state and view records.

The state is flat lists and ints with a hand-written `copy()`, because search
copies it constantly (ARCHITECTURE 5.3). Views are frozen and built by copying,
so they can't leak hidden data (FR-05).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from ...dice import Dice
from ...events import EventLog, EventView
from ...settings import GameSettings
from .board import Board

# Phases
SETUP_SETTLEMENT = "setup_settlement"
SETUP_ROAD = "setup_road"
ROLL = "roll"  # before the roll: roll, or play a development card
DISCARD = "discard"
ROBBER = "robber"
MAIN = "main"
ROAD_BUILDING = "road_building"
YEAR_OF_PLENTY = "year_of_plenty"
TRADE_RESPOND = "trade_respond"
TRADE_CONFIRM = "trade_confirm"
OVER = "over"

EMPTY = -1
SETTLEMENT, CITY = 1, 2


class Streams:
    """Separate RNG streams for dice, the development deck and steals
    (ARCHITECTURE 5.4 point 5): two games on the same seed see the same dice
    even if the players' choices differ. Exposes getstate() like random.Random
    so the conformance checks can verify that apply_chance leaves it alone."""

    __slots__ = ("dice", "dev", "steal")

    def __init__(self, seed: int | str | None = None) -> None:
        self.dice = random.Random(f"dice:{seed}")
        self.dev = random.Random(f"dev:{seed}")
        self.steal = random.Random(f"steal:{seed}")

    def getstate(self) -> tuple:
        return (self.dice.getstate(), self.dev.getstate(), self.steal.getstate())

    def copy(self) -> Streams:
        new = Streams.__new__(Streams)
        for name in self.__slots__:
            r = random.Random()
            r.setstate(getattr(self, name).getstate())
            setattr(new, name, r)
        return new


@dataclass
class CatanState:
    settings: GameSettings
    board: Board
    rng: Streams
    dice: Dice
    events: EventLog

    phase: str
    turn_player: int
    first_player: int
    turn: int = 0  # completed turns since setup (0 during setup and the first turn)
    setup_order: tuple[int, ...] = ()
    setup_step: int = 0
    setup_corner: int = -1  # settlement just placed in setup; its road must touch it

    # Board pieces
    corner_owner: list[int] = field(default_factory=list)  # seat or EMPTY
    corner_level: list[int] = field(default_factory=list)  # 0, SETTLEMENT or CITY
    edge_owner: list[int] = field(default_factory=list)  # seat or EMPTY
    robber: int = 0

    # Cards
    hands: list[list[int]] = field(default_factory=list)  # [seat][resource]
    bank: list[int] = field(default_factory=list)
    dev_hands: list[list[int]] = field(default_factory=list)  # [seat][card], unplayed (VP cards stay here)
    dev_new: list[int] = field(default_factory=list)  # cards the turn player bought this turn, by type
    dev_deck: list[int] = field(default_factory=list)  # counts; a draw picks a card when it happens
    dev_played_turn: bool = False  # a non-VP card was played this turn
    knights: list[int] = field(default_factory=list)  # knights played, per seat

    # Pieces left in each player's supply
    roads_left: list[int] = field(default_factory=list)
    settlements_left: list[int] = field(default_factory=list)
    cities_left: list[int] = field(default_factory=list)

    # Awards
    road_length: list[int] = field(default_factory=list)
    longest_road: int = EMPTY
    largest_army: int = EMPTY

    # Phase details
    rolled: tuple[int, int] | None = None  # dice of this turn's roll
    discard_left: list[int] = field(default_factory=list)  # cards each seat still has to discard
    discard_floor: list[int] = field(default_factory=list)  # discards go in resource order (ARCHITECTURE 5.3)
    return_phase: str = MAIN  # phase to go back to after the robber, Road Building or Year of Plenty
    free_roads: int = 0
    yop_left: int = 0
    yop_floor: int = 0
    offers_made: int = 0
    offer: tuple[tuple[int, ...], tuple[int, ...]] | None = None  # (give, get) from the turn player's side
    responders: tuple[int, ...] = ()
    acceptors: tuple[int, ...] = ()
    counters: tuple[tuple[int, tuple[int, ...], tuple[int, ...]], ...] = ()  # (seat, give, get), turn player's side

    winner: int | None = None


@dataclass(frozen=True)
class CatanView:
    """What one seat may know. Opponents' hands appear only as counts."""

    seat: int
    settings: GameSettings
    board: Board
    phase: str
    current_player: int | None
    turn_player: int
    first_player: int
    turn: int
    setup_order: tuple[int, ...]
    setup_step: int
    setup_corner: int

    corner_owner: tuple[int, ...]
    corner_level: tuple[int, ...]
    edge_owner: tuple[int, ...]
    robber: int

    own_hand: tuple[int, ...]
    own_dev: tuple[int, ...]
    own_dev_new: tuple[int, ...]  # the viewer's cards bought this turn (only when it is the turn player)
    hand_sizes: tuple[int, ...]
    dev_counts: tuple[int, ...]  # unplayed development cards per seat
    dev_new_count: int  # cards the turn player bought this turn (public)
    unseen_dev: tuple[int, ...]  # cards the viewer can't see: deck plus opponents' hidden cards (5.9 item 4)
    bank: tuple[int, ...] | None  # None with hide_bank_cards
    dev_deck_size: int | None  # None with hide_bank_cards
    dev_played_turn: bool
    knights: tuple[int, ...]

    roads_left: tuple[int, ...]
    settlements_left: tuple[int, ...]
    cities_left: tuple[int, ...]
    road_length: tuple[int, ...]
    longest_road: int
    largest_army: int
    public_vp: tuple[int, ...]
    own_vp: int  # the viewer's total including hidden VP cards

    rolled: tuple[int, int] | None
    roll_odds: tuple[float, ...]  # P(sum) for 2..12 if the turn player rolls next
    dice: Dice  # a copy; derivable from public rolls
    discard_left: tuple[int, ...]
    discard_floor: tuple[int, ...]
    return_phase: str
    free_roads: int
    yop_left: int
    yop_floor: int
    offers_made: int
    offer: tuple[tuple[int, ...], tuple[int, ...]] | None
    responders: tuple[int, ...]
    acceptors: tuple[int, ...]
    counters: tuple[tuple[int, tuple[int, ...], tuple[int, ...]], ...]
    winner: int | None
    events: EventView
