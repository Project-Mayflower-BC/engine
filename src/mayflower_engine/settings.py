"""Per-game settings.

Every rule that can vary between games lives here, so a game can be
reproduced from (settings, seed) alone and shipped in a job ticket.
Rules modules read these values; nothing else should hard-code them.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields, replace
from typing import Any, Mapping


class SettingsError(ValueError):
    """Raised for a settings combination that can never be valid."""


@dataclass(frozen=True, slots=True)
class GameSettings:
    # Table
    num_players: int = 4
    vp_to_win: int = 10

    # Robber and discards
    discard_limit: int = 7  # a 7 makes players holding MORE than this discard half
    # Friendly robber blocks the hex: the robber may not be placed on a hex touching
    # a player with friendly_robber_vp or fewer PUBLIC points (hidden VP cards don't count).
    friendly_robber: bool = False
    friendly_robber_vp: int = 2

    # Dice: "random" (2d6) or "balanced". Rules modules map these to dice models.
    dice_mode: str = "random"

    # Colonist option: every bank count is private. Views carry no resource
    # counts for the bank and no count of development cards left. Bots must work
    # them out from the event log (bank = start minus what the log shows moving;
    # dev cards left = 25 minus buys). All training runs with this on
    # (for_training()). Showing the dev-card count in the web UI's shop is a
    # display preference, not a setting: it never changes what a bot knows.
    hide_bank_cards: bool = False

    # Search / self-play guard rails (not rules, but they shape the move list)
    max_trade_offers_per_turn: int = 3
    max_turns: int | None = None  # None = no cap; set for training to bound episodes

    # Expansions and modes are opt-in flags, e.g. {"seafarers"} or {"1v1"}.
    # A rules module must reject flags it doesn't implement (see require_supported).
    expansions: frozenset[str] = frozenset()

    # Free-form options for a specific expansion or mode, so adding one doesn't
    # need a new field here first. Values must be JSON-serialisable.
    options: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.num_players < 1:
            raise SettingsError(f"num_players must be >= 1, got {self.num_players}")
        if self.vp_to_win < 1:
            raise SettingsError(f"vp_to_win must be >= 1, got {self.vp_to_win}")
        if self.discard_limit < 0:
            raise SettingsError(f"discard_limit must be >= 0, got {self.discard_limit}")
        if self.max_trade_offers_per_turn < 0:
            raise SettingsError("max_trade_offers_per_turn must be >= 0")
        if self.max_turns is not None and self.max_turns < 1:
            raise SettingsError("max_turns must be >= 1 or None")
        # Normalise so equal settings compare and hash equal.
        object.__setattr__(self, "expansions", frozenset(self.expansions))
        object.__setattr__(self, "options", dict(self.options))

    def __hash__(self) -> int:
        return hash(json.dumps(self.to_dict(), sort_keys=True))

    # ---- presets -----------------------------------------------------------

    @classmethod
    def standard(cls, **overrides: Any) -> GameSettings:
        """Base game, 4 players, 10 VP. Current project scope."""
        return cls(**overrides)

    @classmethod
    def colonist_ranked(cls, **overrides: Any) -> GameSettings:
        """Colonist ranked 4-player: base rules with balanced dice (confirmed 2026-11-08)."""
        return cls(**{"dice_mode": "balanced", **overrides})

    @classmethod
    def one_v_one(cls, **overrides: Any) -> GameSettings:
        """2-player duel as played on Colonist, the OpenHex 1v1 ladder and the
        HexN duel corpus: 15 VP, discard above 9, friendly robber (no robbing a
        player with 2 or fewer public VP), balanced dice. Out of current scope;
        here so the settings shape already supports it."""
        return cls(
            **{
                "num_players": 2,
                "vp_to_win": 15,
                "discard_limit": 9,
                "friendly_robber": True,
                "friendly_robber_vp": 2,
                "dice_mode": "balanced",
                "expansions": frozenset({"1v1"}),
                **overrides,
            }
        )

    # ---- helpers -----------------------------------------------------------

    def with_(self, **changes: Any) -> GameSettings:
        return replace(self, **changes)

    def for_training(self) -> GameSettings:
        """These settings as used for training: bank counts hidden, so learners
        depend on tracking cards from the log, never on reading the bank."""
        return replace(self, hide_bank_cards=True)

    def require_supported(
        self,
        *,
        player_counts: range | tuple[int, ...],
        expansions: frozenset[str] = frozenset(),
        dice_modes: tuple[str, ...] = ("random",),
    ) -> None:
        """Called by a rules module at new_game() to reject settings it can't play."""
        if self.num_players not in player_counts:
            raise SettingsError(f"{self.num_players} players not supported (supported: {list(player_counts)})")
        unknown = self.expansions - expansions
        if unknown:
            raise SettingsError(f"unsupported expansions/modes: {sorted(unknown)}")
        if self.dice_mode not in dice_modes:
            raise SettingsError(f"dice_mode {self.dice_mode!r} not supported (supported: {list(dice_modes)})")

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["expansions"] = sorted(self.expansions)
        d["options"] = dict(self.options)
        return d

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> GameSettings:
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise SettingsError(f"unknown settings keys: {sorted(unknown)}")
        kwargs = dict(data)
        if "expansions" in kwargs:
            kwargs["expansions"] = frozenset(kwargs["expansions"])
        return cls(**kwargs)
