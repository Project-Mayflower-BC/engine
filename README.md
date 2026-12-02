# mayflower-engine

Headless engine harness for Project Mayflower. The rules of a game sit behind
one interface (`mayflower_engine.game.Game`). Bots, self-play, benchmarks,
conformance tests and the Gymnasium RL env all use that interface. That means
the rules can change or be rewritten without touching them.

Architecture, design decisions and the roadmap are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
The Catan rules the engine implements, with sources and a rule test checklist, are in [docs/RULES.md](docs/RULES.md).

## Setup (uv)

```
uv sync                 # core + pytest
uv sync --extra rl      # + numpy, gymnasium
uv run pytest
uv run python -m mayflower_engine.bench --game catan --games 1000 --seed 0
```

Viewer and replay (recordings stay on your machine; the viewer binds to 127.0.0.1):

```
uv run python -m mayflower_engine.viewer                       # localhost page: recordings from ~/Downloads, or simulate
uv run python -m mayflower_engine.replay ~/Downloads/colonist-*.json   # replay recordings through the rules, list disagreements
MAYFLOWER_RECORDINGS=~/Downloads uv run pytest tests/test_replay.py    # also test against your own recordings
```

Notes on the Catan build (decisions, data findings, open questions) are in [docs/WORKLOG.md](docs/WORKLOG.md).

Python is pinned to 3.12 (`.python-version`) for the widest ML library support.
`pyproject.toml` sets `exclude-newer = "7 days"`, so uv never installs a release
published in the last week (supply-chain cooldown). Run `uv audit` after changing
dependencies.

## Layout

| Path | What |
| --- | --- |
| `settings.py` | `GameSettings`: players, VP target, discard limit, robber, dice mode, expansions, free-form options; presets; JSON round-trip |
| `game.py` | `Game` interface: `new_game`, `current_player`, `legal_moves`, `apply`, `is_terminal`, `winner`, `view_for`, `copy`, `returns`, `determinize`; optional `chance_outcomes` / `apply_chance` / `chance_children` for search over rolls, steals and draws |
| `bots/` | `Bot` interface (FR-06), `RandomBot` baseline, `FlatMonteCarloBot` benchmark |
| `runner.py` | `play_game`: checks every bot move against the legal list, counts time-limit overruns |
| `dice.py` | `RandomDice`, `BalancedDice` (Colonist's balanced dice), `make_dice(settings)`; exact next-roll odds (`outcomes`) and `observe` for rolls decided elsewhere (raises on an impossible roll) |
| `events.py` | Shared append-only event log with per-seat visibility; `view.events` |
| `testing/` | `run_all(game, settings)`: conformance checks every rules module must pass |
| `rl/` | `SeatEnv` Gymnasium env (one learner vs. bots, action masks) + `RLAdapter` per game |
| `games/` | Game registry: rules modules register here (`get_game("catan")`) |
| `games/catan/` | Catan base rules (`rules.py`, `state.py`), board geometry and layouts (`topology.py`, `board.py`), belief tracker (`belief.py`), `DevCardTracker` (`devcards.py`), readable text and JSON (`text.py`, `jsonio.py`) |
| `belief.py`, `serialize.py` | Belief-tracker interface; JSON for views, moves and events |
| `replay/` | Colonist Collector loader and replay through the rules, with a disagreement report |
| `viewer/` | Localhost viewer for recorded and simulated games |

## Adding the Catan rules

1. Implement `Game` in `src/mayflower_engine/games/catan/`, and call
   `settings.require_supported(...)` in `new_game` for whatever it supports.
2. Register it in `games/__init__.py`.
3. Add `tests/test_catan.py` that calls `testing.run_all(CatanGame(), GameSettings.standard())`,
   plus rule tests for specific positions.
4. Write an `RLAdapter` to train with `SeatEnv`.
