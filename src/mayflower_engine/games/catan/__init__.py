"""Catan base-game rules module (docs/RULES.md, ARCHITECTURE section 6).

- `rules.CatanGame`: the rules behind the `Game` interface.
- `topology`, `board`, `constants`: board geometry, layouts and data tables.
- `belief.CatanBelief`: possible opponent hands from one seat's event log.
- `devcards.DevCardTracker`: the development cards a seat can't see.
- `text`: readable descriptions of moves and events.
"""

from .rules import CatanGame
from .state import CatanState, CatanView

__all__ = ["CatanGame", "CatanState", "CatanView"]
