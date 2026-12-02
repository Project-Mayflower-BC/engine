"""Replaying recorded games through the engine's rules (FR-03).

- `colonist.load(path)`: a Collector recording -> GameRecord (board, settings, actions).
- `replayer.replay(record)`: apply the actions through CatanGame and report
  every place where Colonist and our rules disagree.
"""

from .colonist import Action, GameRecord, LoadError, load
from .replayer import ReplayResult, replay

__all__ = ["Action", "GameRecord", "LoadError", "ReplayResult", "load", "replay"]
