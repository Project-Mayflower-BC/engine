from __future__ import annotations

import numpy as np

from ..games.toy import CHARM_NAMES, DECK_COUNTS, ToyView
from .env import RLAdapter

# Fixed action ids. Seat-targeted moves (thief, confirm) use relative seats
# (1 = next player) so a policy transfers between seats.
_FIXED = {"roll": 0, "buy": 1, "draw": 2, "gold": 3, "star": 4, "end": 5, "accept": 6, "reject": 7, "cancel": 8}
_OFFER_BASE = len(_FIXED)  # + charm
_THIEF_BASE = _OFFER_BASE + len(CHARM_NAMES)  # + relative seat - 1
_PHASES = ("roll", "main", "respond", "confirm")


class ToyAdapter(RLAdapter):
    def __init__(self, num_players: int) -> None:
        self.n = num_players
        self._confirm_base = _THIEF_BASE + (num_players - 1)

    @property
    def num_actions(self) -> int:
        return self._confirm_base + (self.n - 1)

    @property
    def observation_size(self) -> int:
        # phase one-hot, played_charm, own hand, offer on table (charm one-hot),
        # per relative seat: coins, vp, hand size, is acceptor; deck size; played by type
        return len(_PHASES) + 1 + len(CHARM_NAMES) + len(CHARM_NAMES) + 4 * self.n + 1 + len(CHARM_NAMES)

    def move_to_action(self, move: tuple, seat: int) -> int:
        kind = move[0]
        if kind == "offer":
            return _OFFER_BASE + move[2]
        if kind == "thief":
            return _THIEF_BASE + (move[1] - seat) % self.n - 1
        if kind == "confirm":
            return self._confirm_base + (move[1] - seat) % self.n - 1
        return _FIXED[kind]

    def observe(self, view: ToyView) -> np.ndarray:
        vp_scale = float(view.settings.vp_to_win)
        obs = [float(view.phase == ph) for ph in _PHASES]
        obs.append(float(view.played_charm))
        obs += [c / 5.0 for c in view.own_hand]
        obs += [float(view.offer is not None and view.offer[1] == c) for c in range(len(CHARM_NAMES))]
        for k in range(self.n):
            s = (view.seat + k) % self.n
            obs += [view.coins[s] / 10.0, view.vp[s] / vp_scale, view.hand_sizes[s] / 5.0, float(s in view.acceptors)]
        obs.append(view.deck_size / sum(DECK_COUNTS))
        obs += [p / t for p, t in zip(view.played, DECK_COUNTS)]
        return np.asarray(obs, dtype=np.float32)
