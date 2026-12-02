"""Gymnasium wrapper: one learning seat against fixed opponent bots.

The env is game-agnostic. Each game supplies an RLAdapter that maps moves to
a fixed-size discrete action space and views to a flat observation vector.
The legal-move mask is in info["action_mask"] (MaskablePPO etc. read it).

    env = SeatEnv(ToyGame(), ToyAdapter(4), GameSettings(), opponents=[RandomBot()] * 3)
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from typing import Any, Sequence

import gymnasium as gym
import numpy as np

from ..bots.base import Bot
from ..game import Game
from ..settings import GameSettings


class RLAdapter(ABC):
    """Fixed encoding of one game's moves and views for neural networks."""

    @property
    @abstractmethod
    def num_actions(self) -> int: ...

    @property
    @abstractmethod
    def observation_size(self) -> int: ...

    @abstractmethod
    def move_to_action(self, move: Any, seat: int) -> int:
        """Action id for `move` made by `seat`."""

    @abstractmethod
    def observe(self, view: Any) -> np.ndarray:
        """float32 vector of length observation_size, from the seat's own view only."""

    def action_mask(self, legal_moves: Sequence[Any], seat: int) -> np.ndarray:
        mask = np.zeros(self.num_actions, dtype=np.int8)
        for m in legal_moves:
            mask[self.move_to_action(m, seat)] = 1
        return mask


class SeatEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(
        self,
        game: Game,
        adapter: RLAdapter,
        settings: GameSettings,
        opponents: Sequence[Bot],
        learner_seat: int | None = 0,
        time_limit: float | None = None,
        illegal_action_penalty: float | None = None,
        auto_play_forced: bool = True,
    ) -> None:
        """learner_seat=None picks a random seat each episode (cancels seat advantage).

        auto_play_forced: when the learner has exactly one legal move (e.g. the
        roll), play it without asking, so the agent only sees real decisions.

        An action outside the mask raises ValueError by default. With
        illegal_action_penalty set, it is ignored instead (state unchanged)
        and returns that reward, for learners that don't support masking."""
        if len(opponents) != settings.num_players - 1:
            raise ValueError(f"need {settings.num_players - 1} opponents, got {len(opponents)}")
        self.game = game
        self.adapter = adapter
        self.settings = settings
        self.opponents = list(opponents)
        self.fixed_seat = learner_seat
        self.time_limit = time_limit
        self.illegal_action_penalty = illegal_action_penalty
        self.auto_play_forced = auto_play_forced
        self.action_space = gym.spaces.Discrete(adapter.num_actions)
        self.observation_space = gym.spaces.Box(-np.inf, np.inf, shape=(adapter.observation_size,), dtype=np.float32)
        self._seed_rng = random.Random()
        self.state: Any = None
        self.seat = 0
        self._bots: list[Bot | None] = []
        self._legal: list[Any] = []

    # ---- gym API -------------------------------------------------------------

    def reset(self, *, seed: int | None = None, options: dict | None = None):
        super().reset(seed=seed)
        if seed is not None:
            self._seed_rng.seed(seed)
        game_seed = self._seed_rng.getrandbits(32)
        n = self.settings.num_players
        self.seat = self.fixed_seat if self.fixed_seat is not None else self._seed_rng.randrange(n)
        others = iter(self.opponents)
        self._bots = [None if s == self.seat else next(others) for s in range(n)]
        for s, bot in enumerate(self._bots):
            if bot is not None:
                bot.reset(s, self.settings, game_seed)
        self.state = self.game.new_game(self.settings, game_seed)
        self._advance()
        return self._obs(), self._info()

    def step(self, action: int):
        move = self._action_to_move(int(action))
        if move is None:
            if self.illegal_action_penalty is None:
                raise ValueError(f"action {action} is not legal now; use info['action_mask']")
            return self._obs(), float(self.illegal_action_penalty), False, False, self._info()
        self.state = self.game.apply(self.state, move)
        self._advance()
        terminated = self.game.is_terminal(self.state)
        reward = self.game.returns(self.state)[self.seat] if terminated else 0.0
        return self._obs(), float(reward), terminated, False, self._info()

    def action_masks(self) -> np.ndarray:
        """sb3-contrib MaskablePPO convention."""
        return self.adapter.action_mask(self._legal, self.seat)

    # ---- internals -------------------------------------------------------------

    def _advance(self) -> None:
        """Let opponents move (and play the learner's forced moves) until the
        learner has a real decision or the game ends."""
        game = self.game
        while not game.is_terminal(self.state):
            seat = game.current_player(self.state)
            legal = game.legal_moves(self.state)
            if seat == self.seat:
                if not (self.auto_play_forced and len(legal) == 1):
                    break
                move = legal[0]
            else:
                move = self._bots[seat].choose_move(game.view_for(self.state, seat), legal, self.time_limit)
            self.state = game.apply(self.state, move)
        self._legal = [] if game.is_terminal(self.state) else list(game.legal_moves(self.state))

    def _action_to_move(self, action: int) -> Any | None:
        for m in self._legal:
            if self.adapter.move_to_action(m, self.seat) == action:
                return m
        return None

    def _obs(self) -> np.ndarray:
        return self.adapter.observe(self.game.view_for(self.state, self.seat))

    def _info(self) -> dict:
        return {"action_mask": self.action_masks(), "seat": self.seat}
