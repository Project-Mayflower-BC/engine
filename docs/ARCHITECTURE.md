# Engine Architecture

**Status:** Phase 1 prototype · **Updated:** 2026-11-05 · **Repo:** `Project-Mayflower-BC/engine`

## 1. Purpose

The engine is the headless core that every other part of the project runs on: the bots, self-play and RL
training, opening review, move review, practice and the Arena. Phase 1 builds a harness first. The harness
defines how a game is played, checked, benchmarked and trained on. The Catan rules are then written to plug
into it.

Requirements covered: FR-04 (legal play), FR-05 (hidden-information views), FR-06 (bot interface and
baselines), NFR-04 (throughput measurement), and section 2.7 (seeded determinism, configurable settings,
a Python-first performance path).

## 2. Layers

```
 tools (generic)    bench · runner.play_game · testing.run_all · rl.SeatEnv
        │                         │
        ▼                         ▼
 Game interface  ◄────────►  Bot interface
 + GameSettings              choose_move(view, legal_moves, time_limit)
        │
        ▼
 rules modules      games/catan
```

- **Rules modules** implement `Game`. They are the only code that knows the rules of a specific game.
- **Tools** use only the `Game` and `Bot` interfaces. They work unchanged for any rules module, and for a
  later Rust rewrite of slow code paths behind the same interface (I-6).
- **Bots** only ever receive a view and the legal moves. They never see the full state.

## 3. Design style

The interfaces are object-oriented, and everything that passes through them is plain data.

| Thing | Form | Why |
| --- | --- | --- |
| `Game`, `Bot`, `RLAdapter` | Abstract classes | Rules modules and bots can be swapped |
| State | Plain record of lists and ints, no methods | Fast `copy()` for search; easy to port to Rust |
| Move | Small immutable value (tuple or frozen dataclass) | Hashable, so it can be compared and counted |
| View | Frozen record built by copying | Can't leak hidden data (FR-05) |
| Settings | Frozen record that converts to and from JSON | Goes straight into job tickets |

Rules are pure functions: `apply(state, move) -> new_state`. The `Game` object itself stores nothing.
Rules are code, not config. Each rules module keeps its constants as data tables (board topology and
adjacency, costs, deck composition, ports, piece limits), so variants mostly mean different tables plus
settings.

## 4. Components

### 4.1 `GameSettings` (`settings.py`)

Every rule that can vary between games, so that **(settings, seed) fully defines a game**.

| Field | Default | Notes |
| --- | --- | --- |
| `num_players` | 4 | Project scope is 4-player; the engine doesn't hard-code it |
| `vp_to_win` | 10 | 1v1 is played to 15 |
| `discard_limit` | 7 | A 7 makes players holding more than this discard half |
| `friendly_robber`, `friendly_robber_vp` | False, 2 | |
| `dice_mode` | `"random"` | `"balanced"` is Colonist's balanced dice, built in `dice.py` (5.8) |
| `hide_bank_cards` | False | Colonist option. When set, every bank count is private: no resource counts and no dev-cards-left count in views. **All training runs with it on** (`settings.for_training()`). The web UI's "show dev cards left in the shop" toggle is a display preference only and never changes what a bot knows |
| `max_trade_offers_per_turn` | 3 | Keeps the move list, random play and search bounded |
| `max_turns` | None | Safety cap for training; a game that hits it ends with no winner |
| `expansions` | `{}` | Opt-in flags, e.g. `{"seafarers"}`, `{"1v1"}` |
| `options` | `{}` | Free-form, mode-specific values (must convert to JSON) |

Presets: `standard()`, `colonist_ranked()`, `one_v_one()`. `one_v_one()` is the duel as played on Colonist,
the OpenHex ladder and the HexN corpus: 15 VP, discard above 9, friendly robber at 2 public VP, balanced dice.
A rules module calls
`settings.require_supported(...)` in `new_game`, so unsupported settings fail immediately rather than
partway through a game.

### 4.2 `Game` interface (`game.py`)

| Method | Contract |
| --- | --- |
| `new_game(settings, seed)` | Starting state; rejects settings the rules don't support |
| `current_player(state)` | Seat to decide now (may not be the turn player: discards, trade responses); None when over |
| `legal_moves(state)` | Every legal move for that seat, in a fixed order; non-empty until the game ends |
| `apply(state, move)` | Returns a new state and never changes its input; raises `IllegalMove(move, reason)` |
| `is_terminal`, `winner`, `returns` | Whether the game is over, the winner, and the payoff per seat (1 for the winner, 0 otherwise) |
| `view_for(state, seat)` | What the seat may know, built by copying |
| `copy(state)` | Fast hand-written copy (the default deep copy is slow) |
| `determinize(view, rng)` | Samples a full state consistent with the view, for search bots |
| `chance_outcomes(state, move)` | Optional. Every way chance can resolve the move (each roll total, each card a steal or a dev-card draw could give), as `(outcome, probability)`; `((None, 1.0),)` for a move with no chance |
| `apply_chance(state, move, outcome)` | Optional. `apply` with chance forced to that outcome; doesn't touch the RNG |
| `chance_children(state, move)` | `(outcome, probability, next state)` for each outcome. Recurse on it to look several rolls ahead |

Randomness (dice, card draws, steals) comes from an RNG stored in the state, so the same seed and moves
always give the same game. Copying a state copies its RNG too.

Chance is attached to the move that causes it, rather than being a separate "chance player", so the runner,
bots and RL env are unchanged and only search uses the chance methods. Probabilities come from what is
still possible (cards left in the deck, cards in the victim's hand, the dice model's `outcomes`), never from
a pre-shuffled order. So decks are stored as counts, and a draw picks a card when it happens. The toy game
shows the pattern.

### 4.3 Bots (`bots/`)

- `Bot.reset(seat, settings, seed)` is called before each game. `choose_move(view, legal_moves, time_limit)`
  returns a move, and `win_probability(view)` returns an estimate (FR-06).
- `RandomBot` is the baseline. `FlatMonteCarloBot` is the benchmark: for each move it samples hidden
  information, plays the game out randomly, and picks the best average result.

### 4.4 Runner and benchmark (`runner.py`, `bench.py`)

- `play_game(game, bots, settings, seed)` rejects any bot move that isn't in the legal list (`BotError`).
  It counts time-limit overruns per seat and returns a `GameResult` with the winner, returns and move list.
- `uv run python -m mayflower_engine.bench --game catan --games 1000` measures games per second for NFR-04.

### 4.5 Conformance suite (`testing/`)

`run_all(game, settings, bad_moves)` checks that:
1. Random games finish, every listed move applies, and the move list is never empty and always in the same order.
2. `apply` never changes its input.
3. The same seed gives the same game.
4. `copy` is independent of the original, including its RNG.
5. Views share no objects with the state, and an old view doesn't change later (FR-05).
6. Each seat's event log only grows and never rewrites past events.
7. A state built by `determinize` gives the same view and the same legal moves.
8. Moves that aren't legal raise `IllegalMove`.
9. If the game implements chance outcomes: they are distinct, with probabilities above 0 that sum to 1.
   `apply_chance` is pure, deterministic, leaves the RNG alone and rejects outcomes that aren't listed.
   `apply` always lands on one of the listed outcomes (`check_chance`).

Every rules module must pass `run_all`. Rule-specific behavior, such as a city requiring your own
settlement, is tested separately against specific positions.

### 4.6 Event log (`events.py`)

Every view carries `view.events`, the ordered list of everything that seat has seen. Bots use it to count
cards and track hands.
- **Event format:** each event is an immutable tuple such as `("roll", seat, value)` or
  `("trade", a, b, gave, got)`. `log.append(event)` records a public event, and
  `log.append(event, {seat, ...})` records a private one (a stolen card is visible to the thief and the
  victim only).
- **Streams:** each seat has its own stream. One extra stream holds every event, for replay and review
  (`log.all()`), and is never given to bots.
- **Sharing instead of copying:** copying or filtering the whole log on every move made long games
  quadratic. So `EventLog.copy()` shares streams and only copies a stream when two copies diverge.
  `view_for` hands out an `EventView`, a fixed-length read-only window. Both are O(1) per move.
- **Bots:** use `events.since(n)` to process only new events.
- **Determinize:** `EventLog.from_view(view.events, seat, n)` rebuilds a log for search, since other
  seats' private events are unknown.

### 4.7 Player trading

Trading is an ordinary part of the move list, so any bot can offer, accept, reject and confirm trades.
1. The turn player makes an offer, which is a move.
2. `current_player` then moves to each other player in seat order, and each one accepts or rejects. Only
   a player who can pay may accept.
3. The offerer confirms with one of the players who accepted, or cancels.

`settings.max_trade_offers_per_turn` caps the offers per turn, so random play and search always finish.
The runner, conformance tests and RL env all handle these decisions made out of turn.

### 4.8 RL (`rl/`, optional `rl` extra)

- `SeatEnv` is a Gymnasium env: one learning seat plays against fixed bots, the learner's seat can be random
  each episode, and the reward is the learner's return at the end of the game.
- Legal actions are in `info["action_mask"]`, and in `action_masks()` for maskable PPO.
- When the learner has only one legal move (such as the roll), the env plays it automatically
  (`auto_play_forced`), so the agent only sees real decisions.
- Illegal actions raise an error by default. An optional penalty mode is available for learners that can't
  use masks.
- Each game provides an `RLAdapter` that turns moves into fixed action numbers and views into an
  observation vector. For Catan, this encoding is a design task in its own right.

## 5. Planned additions

### 5.1 Belief tracking (Phase 1, FR-03 / FR-05)

The event log (4.6) is built. Next is a generic belief-tracker interface: `update(event)`,
`possible_hands(seat)` and `sample(rng)`. It keeps, for each opponent, the hands they could be holding,
narrowing them with public events such as gains, spends and trades, and branching on hidden steals.
`determinize` samples from it instead of uniformly. Test: in self-play, the true hand must always be among
the possible hands.

**Development cards are built (`games/catan/devcards.py`).** `DevCardTracker` is one viewer's record of
every development card that viewer can't see.
- `unseen()`: the pool of cards the viewer can't see, which is the deck plus all opponents' hidden cards.
  Catan views carry this pool, and `determinize` deals opponents' cards from it.
- Public facts per opponent: how many hidden cards they hold, how long they've held each, and their passes.
- **Knight evidence from the robber.** A *pass* is a turn where an opponent:
  - held a card bought before that turn,
  - had the robber on their hexes, and
  - played no development card.

  Each pass multiplies the odds of "a Knight among the cards playable then" by
  `1 − knight_play_rate × pressure`. Pressure is 0..1, so a blocked 6 or 8 counts more than a dead hex. The
  odds that move away from Knight go to the other types, mostly VP cards.
- The posterior is exact for each seat. It is tested against a simulation, and `own_draw_odds()`,
  `expected_hand(seat)`, `p_knight(seat)` and `sample_hands(rng)` all read from it.
- `knight_play_rate` (default 0.8) should be fitted from games.

### 5.2 Robber deals: promises (later phase; the option is built in now)

Robber deals are offers on a 7 or a knight, before the robber moves. Either side can start one:
- **No-block:** "give me X and I won't put the robber on your hexes".
- **No-steal:** "give me X and I won't steal from you".
- **Asking the table:** "will anyone give me a no-block deal for wheat?"

The engine doesn't force anyone to keep a deal, but every promise is public, so it works like a promise in
practice. Modelling:
- **A deal is a player trade with a promise attached.** It goes through the same offer → responses →
  confirm flow as 4.7, but in a robber-deal window between rolling the 7 (or playing the knight) and
  moving the robber. One side gives resources, and the other side gives a promise such as
  `("no_block", by, to)` or `("no_steal", by, to)`.
- **Promise ledger:** accepted promises go into the state's public promise ledger and the event log.
  Moving the robber against a promise is legal, but the engine logs a public `("promise_broken", ...)`
  event. Bots read the ledger and that history to learn trust and reputation (this feeds FR-18,
  Grudge-holder).
- **Settings:**
  - `options["robber_deals"]` turns the deal window on (off until that phase).
  - `options["enforce_promises"]` makes the engine remove promised hexes and victims from the legal robber
    moves, a simpler variant for training.
- **Replay:** the Collector already records Colonist chat (check Colonist's terms first, 5.8). A replayed deal is the chat message with the
  promise, linked to the trade that follows it. The replay layer turns that pair into one deal move and
  can flag when a promise was broken.

The pieces built now that make deals a later addition rather than a redesign are: the event log, trades
made out of turn, and the `options` field.

### 5.3 Lessons from the Catanatron community

These come from the Catanatron Discord `#general` and `#machine-learning-talk` exports (Oct 2025 to
Jun 2026). Use them as ideas only. Catanatron is GPL-3.0, and the other projects mentioned have their own
licenses, so don't copy their code.

**Most of that discussion is about 1v1** (15 VP, no player trades, exact card counting). 4-player games
are longer, branch more because of trades and trade responses, and hide more information, so the speed
and strength numbers below aren't directly comparable to ours.

**Rules module design (for the team writing Catan)**
- **Discard one card at a time.** Catanatron discarded randomly because choosing a whole discard set
  explodes the action space. The working fix is a discard phase where the player picks one resource per
  move until they are at the limit. Do the same for Year of Plenty (two single picks).
  - The discard is still planned as a whole. The view shows how many cards are left to discard, so a
    bot sees its earlier picks when it makes the next one. Search plans the whole sequence, and a
    learning bot learns it.
  - Discarding is strategic. Players keep cards that work toward their next build, and they sometimes
    throw away the cards the robber is likely to steal from them, so the player who rolled the 7 can't
    get them. Since discards happen before the steal, that is a legal and real tactic. The engine
    doesn't need special support for it. It needs the event log, the possible-hands tracker (so a bot can
    tell what the roller needs) and turn order. Bots value it through evaluation or learn it.
  - To avoid duplicate orderings, discards can be required in resource order (e.g. no brick after ore),
    so "wood then ore" and "ore then wood" are the same single sequence.
- **Keep the move list in a fixed, sensible order.** Search can reuse work and look far deeper when moves
  are always generated in the same order. Our "fixed order" rule (4.2) is the start of this.
- **Copying the game state is the main cost in search.** A search bot asks "what if I do X, then they do
  Y?". To try that without changing the real game, it copies the game state (board, hands, deck, robber,
  whose turn it is) and plays the moves forward on the copy. It does this thousands of times per
  decision. A deep copy duplicates every nested piece of the state, which is slow. In Catanatron about
  30% of search time is copying, followed by road building and longest-road work. So keep the state small
  and flat with a hand-written `copy()`, and keep longest road incremental. The other option is to make
  a move on a single state and undo it afterwards. That's only worth building if copying dominates.
- **Leaked hidden information is a common bug** in other Catan environments, and it makes bots hard to
  compare fairly. Our view isolation and conformance checks (FR-05) are a real advantage. Keep them strict.
- **Hidden information in practice:** in 1v1 a careful player can count cards exactly. In 4-player,
  steals between other players hide cards, so you track the set of possible hands, and with
  `hide_bank_cards` the bank stack sizes are hidden too. That's the belief tracker in 5.1. Dev cards can be
  modelled with a hypergeometric distribution from the known deck.
- **Settings to carry from Colonist replays:** discard limit, friendly robber, dice setting, VP target,
  hide bank cards, max players. These are all in `GameSettings`.

**Speed reference points (NFR-04)**
- Catanatron in Python: about 1,000 random-vs-random games in 11 s, about 90 games/s, at 10 VP, 1v1.
- A Rust AlphaZero framework: 100,000 random games in 12 s. Its strong bot ran about 100k position
  evaluations/s using batched neural-network inference on GPUs.
- Expect a Python Catan module in the tens to low hundreds of random games per second. A Rust port of
  the hot paths (I-6) is the long-term route to fast self-play.
- A GPU (CUDA) speeds up neural-network evaluation, not the game rules. Rules code is branchy and runs
  one step at a time, so it runs on the CPU, and games per second comes from the CPU and the language.
- **If there's a rewrite, use Rust.**
  - Go would probably be about 20–50× faster than Python and somewhat slower than Rust, because of its
    garbage collector and fewer low-level controls.
  - The deciding factor is Python interop. Rust compiles into a normal Python module (PyO3 / maturin),
    so a Rust engine can sit behind the same `Game` interface and work with numpy, gymnasium and torch.
    Go has no comparable route.
  - Port only the profiled hot paths, after the Python version is correct.

**Bots and training**
- Catanatron's strongest bot is alpha-beta at depth 2 with a hand-tuned value function. Depth 3 was
  slower but not stronger. Most PPO attempts won about 10% or less against it.
- What has worked:
  - **Imitation, then PPO:** first learn to copy the value-function bot, then improve with PPO against
    it. Reported about a 70% win rate against alpha-beta depth 2.
  - **AlphaZero + information-set determinization:** gumbel exploration, a 4-layer graph network of about
    3M parameters, and around 1,300–1,400 input features. Around 1900 Colonist Elo after about 48 h on two
    high-end GPUs.
- Practical lessons:
  - Rich, redundant features (production per number, distance to the next settlement spot, road network
    features) speed up learning more than a bigger model does.
  - Batch the leaf positions in MCTS before running the neural network on them.
  - Track average game length as a training metric: it drops as the bot gets stronger.
- **Player trading is unsolved.** No public bot trades with players. Search bots can loop forever on
  trades, which is why we cap offers per turn. RL bots learn to spam bad offers unless rejected offers
  cost something, so the reward needs a small penalty per rejected offer (with total shaping kept below
  the win reward). Trading is where a 4-player project can stand out.
- **The dice model matters.** Strong players use Colonist's balanced dice when deciding how many cards to
  hold. Bots should get the dice model's current probabilities as features once `dice_mode="balanced"`
  exists (I-12).

### 5.4 Lessons from three research projects (Nov 2026)

Sources:
- catan.bokonon.de: 3-player PPO bot built on Catanatron.
- hexn.brsm.dev/blog: the HexN project, mostly 4-player, with trading. Its HexSet engine is GPL-3.0.
- mcrco/catanrl-v2 report: C++ engine, PufferLib PPO and MCTS, 2–6 players, mostly 1v1. No license, so
  all rights are reserved.

Use these as ideas only. Don't copy any of their code.

**Speed decides how much training you can afford.**

| Project | Engine | Throughput |
| --- | --- | --- |
| bokonon | Python (Catanatron) | ~9 games/s on a 4-core laptop including learning; ~116 games/s on a 32-core rented machine; ~28M games of practice in total |
| catanrl-v2 | C++20 | 17k–42k agent decisions/s for PPO on one consumer GPU (RTX 2070 Super ~42k); a 400M-step run is ~6.5 h |
| canopy | Rust | 100k random games in 12 s |

The fast projects put the hot loop in compiled code. That covers the rules, the observation encoder, the
action codec, a multi-game env, the hand tracker and batched search, so training, search and deployment
all run the same code.

**Structural rules we adopt**
1. **Batch over many games.** A neural-network forward pass has a large fixed cost (HexN: ~12.5 ms
   eager, ~1.5 ms with CUDA graphs, plus ~25 µs per position). So training steps hundreds of games in
   lockstep and evaluates every waiting decision in one forward pass, and search collects leaves in
   batches. We need a vectorized runner/env and a batched bot call (`choose_moves(views, legal)`)
   alongside the per-game API.
2. **Make Catan moves integers from a fixed action codec.** Each move is its action id (examples: 292
   actions in bokonon, 249 in canopy, per-node readouts in HexN). Masks and policy outputs then need no
   translation, and the codec goes with the rules module, not the RL layer. The team should decide this
   before writing `rules.py`.
3. **Encode observations with the rules, relative to the seat.** Store the board as graph data (tiles,
   corners, edges, adjacency). Graph networks generalise to new boards, while fixed-position inputs
   memorise them.
4. **Randomise boards fully, and test on boards never seen in training.** Bokonon's worst bug was
   Catanatron always numbering from the same corner. Win rate fell from 74.3% to 49.4% once the corner
   was randomised. Use fixed held-out board seeds for evaluation.
5. **Use separate RNG streams for dice, the dev deck and steals.** Two bots on the same board seed then
   face the same dice. Fixed dice cut evaluation noise noticeably in HexN.
6. **Use one code path everywhere.** HexN lost 11–14 pp online to bugs where the live path built state or
   bots differently from training and evaluation (for example, a longest-road cache left at zero). Every
   cache must survive `copy()` and `determinize()`.
7. **Search only from the view, never the true state.** HexN found its MCTS rooted on the true state,
   which changed 2 of 6 decisions. Our bots only get views, and `run_all` checks that.
8. **Track hands exactly; it's cheap.** catanrl-v2's exact tracker keeps weighted hypotheses over hidden
   steals (cap 4,096; at most 748 seen, 2 on average) and costs about 12 µs per sampled world, the same as
   an approximate tracker that was off by 0.12–0.18 total variation. This shapes `belief.py` (5.1).
9. **Trading is where 4-player games are won, and it's expensive.**
   - Value: a trade that helps both sides exists in ~6% of 4-player positions (only 0.3% in 1v1).
     Proposing trades the critic likes gave +20.5 pp, and two trading bots against two non-trading
     copies won 62–63% of games.
   - Cost: trading took a greedy game from 360 to 1,892 actions (HexN), made a game ~10× slower
     (bokonon), and pricing trades reached ~90% of self-play time (HexN).
   - Design: keep trading switchable (`max_trade_offers_per_turn = 0` turns it off), cap it at 2–3 offers
     per turn (nearly free), use small offers (1:1, 2:1, 1:2), and price offers with one batched forward,
     not by copying and playing out.
   - Ask order: HexN's offers stopped at the first player clockwise who accepted, which biased results
     by seat. Our flow collects every response and lets the offerer choose, which avoids this.
10. **Test the rules against the rulebook.** Catanatron had real bugs: longest road undercounted 1,763
    times in 300 random games, and a player could win on someone else's turn. These belong in
    `test_catan_rules.py`.
11. **Make evaluation paired and seat-rotated.** Play every board in every seat order, report confidence
    intervals, keep separate fixed tables with trading on and off, and stamp results with the code
    version. Which seat sits right after a strong opponent noticeably changes 4-player results. This
    shapes `arena/`.

**Bot and training lessons (later phases)**
- What worked: PPO self-play on a graph network, then search on top of the policy (+3 to +12 pp, with
  more simulations helping); imitation learning first, then PPO; averaging recent checkpoints; a cheap
  "can I win this turn?" check.
- What failed or did nothing: AlphaZero-style distillation from shallow search (it degraded the policy
  in both catanrl-v2 and HexN); a bigger network on the same data; hand-written specialist rules;
  using the value head as the search leaf instead of the policy.
- Most reported results are 1v1 or 3-player. HexN is the main 4-player reference, and its 4-player
  gains are smaller and noisier.

**Language path.** Write the Python Catan module first and treat it as the reference version. A Rust
port (PyO3) can then sit behind the same `Game` interface. It must pass `run_all` and replay recorded
Python games bit for bit, the way catanrl-v2's C++ engine is kept in lockstep with Catanatron.

### 5.5 Trading and communication (designed now, built in stages)

Player trading and table talk are where this project can stand out (see 5.4), and both are hard to
retrofit. So the engine is designed for them from the start, even though trade valuation (FR-10) and
table talk (FR-15) come in later phases. Nothing here should need a rewrite later.

**Principle: bots talk in structured intents inside the engine, and an LLM only translates at the edge
for humans.**

```
human chat ──► LLM / parser: text → intent ──┐
                                             ▼
        engine: intents + trades are moves; recorded in the public event log
                                             │
   bot (policy / search) chooses an intent ──┴──► LLM / templates: intent → text ──► human
```

- Self-play needs millions of games, so an LLM can't sit inside training. Intents are cheap moves that
  bots learn like any other action.
- The bot decides and the LLM only phrases, so decisions stay reproducible and an LLM can't invent deals.
- Templates can stand in for the LLM (I-4), so the system works without one.

**Engine pieces, all capped and switchable from settings:**

| Piece | Form | Setting |
| --- | --- | --- |
| Player trade | offer → each other seat accepts or rejects → offerer confirms one, or cancels | `max_trade_offers_per_turn` (0 = off) |
| Open request | "anyone have X?": others reply with offers, and the requester picks one | `options["open_requests"]` |
| Counter-offer | a reply to an offer with changed terms, once per responder | `options["counter_offers"]` |
| Robber deal | a trade with a promise attached: no-block or no-steal (5.2) | `options["robber_deals"]`, `options["enforce_promises"]` |
| Intent message | a free, capped, non-binding move: e.g. `("say", "leader_is", seat)`, `("say", "not_a_threat")`, `("say", "team_up_against", seat)`, or `("say", "quiet")` | `options["intents"]`, `options["max_intents_per_turn"]` |

- Every piece goes into the event log, so promises, refusals and grudges can be tracked by bots, the
  belief tracker, reviews and play styles (FR-18).
- Intents never change the board or cards. Only trades and promises do.
- Messages don't end a turn, and per-turn caps keep games finite and the move list bounded.

**Built in stages:**
1. **Q1:** the trade flow in the rules and the intent schema (the list of
   intents and their arguments), so the move list and observation already have room for them. Bots can
   ignore intents.
2. **Q2:** a rule-based trader (proposes trades and accepts by a simple valuation), template phrasing
   for intents, and a proof-of-concept LLM parser and phraser for the web UI.
3. **Later:**
   - Trade valuation by win-probability change minus the leader's gain, with a ~2 pp floor (FR-10).
   - A network that can veto the rule trader's offers, then learned proposals with a small penalty for
     rejected offers.
   - A per-opponent acceptance model.
   - A human model trained on chat and trades. Colonist's terms forbid training on its data without
     written permission, so this needs either that permission or our own web UI games (5.8).
   - Table talk tied to play styles (FR-18).

**Watch-outs:**
- Trading makes games much longer. That's what the batched env and the Rust port are for.
- Evaluate trading only against opponents that trade, with fixed trade-on and trade-off tables.
- Test against bots that refuse bad deals, so a bot can't learn to farm a naive acceptor.

### 5.6 Web UI support (Q2)

The web UI (practice against bots, review) uses the same engine, so it needs:
- **A step-by-step session API.** Start a game, read the view for a seat, submit a move, and let bots move
  until a human has to decide. This reuses the runner's per-move steps, but the session waits for a human
  between moves instead of looping to the end.
- **A human player** behind the `Bot` interface, whose move arrives from the UI.
- **JSON for settings, views, moves and events.** Settings already convert to and from JSON. Views and
  moves must convert cleanly too, and every move needs a readable description for the UI and the log.
- **No hidden data in API responses.** The API serves only `view_for(seat)` of the human's seat, the same
  FR-05 rule bots follow.

### 5.7 Later phases

- Learning bots (PPO, AlphaZero-style) and PyTorch, once I-5 is decided. The RTX 5070 needs CUDA wheels that support it.
- Colonist replay (FR-03 loader), balanced dice (I-12), the Arena with Elo (FR-16), and hard time limits
  enforced by running bots in worker processes (NFR-01).

### 5.8 Lessons from Jul–Nov 2026

Sources:
- Catanatron `#general`, Jul to Nov 2026.
- Colonist's balanced-dice blog posts and the dice code they link to.
- OpenHex (`bovard/open-hex`, Apache-2.0).
- The HexN research notes (hexn.brsm.dev, Nov 2026) and its duel corpus.
- Catanatron issues and PRs #344, #371, #377 and #379.
- The MIT write-up of the Stratego result.

The canopy and Catan-data/dataset repos linked earlier are no longer public. As before, use these as ideas
only, and don't copy code. Most numbers below are self-reported.

**Where bots stand** (Colonist ratings unless noted)

| Bot | Strength | How |
| --- | --- | --- |
| HexN (0xBrsm) | 4p 1,908 (peak #32); 1v1 2,448 (peak #25); 65.5% vs ranked humans in 1v1 (255 games) | PPO from scratch, 64-wide graph network, ~160K–300K parameters, ~3M games to reach ~2,400 |
| colonizing-pig (weihu.ca) | 1v1 #1 at 2,552 on 2026-11-09 (313 games, 62.9%; 71% over its last 100 bot-played games); 66% vs VINCO, 74% vs twosheep JAx Expert (100 games each) | C++ bitboard engine, small learned evaluator plus whole-turn search on CPU, ~38 s per game. HexN's live version scored 48% against it over 400 games (5.9) |
| Rehex (rules only) | ~1,550 4p, ~1,600 1v1 | Hand-written reflex bot; a cheap fixed reference |
| Catanatron AlphaBeta(2) | ~850 ± 40, about the 10th percentile | Beats Colonist's "hard" bot 53.8% in 1v1, but wins only 12.4% against three of them in 4p (no trading) |
| Colonist "hard" bot | below Catanatron in 1v1 | Rules only, no search, but it trades |

- A small policy network is enough. Training time goes into games, not into model size.
- A rules bot gets to about 1,600. HexN reached the high 1,600s in 4p with no trading, and passed 1,800 with
  trading but almost no chat.

**Balanced dice (I-12): built in `dice.py`.** This follows Colonist's dice code wherever it differs from the
blog.
- The deck holds 36 cards, one per ordered dice pair. The sum is drawn with weight (cards of that sum left) /
  (cards left), and the pair is chosen uniformly among the remaining pairs with that sum.
- The deck reshuffles when **fewer than 13** cards are left, so there are 24 draws per cycle. OpenHex and
  catanrl-v2 reshuffle at 13 or fewer, which is off by one.
- Recency: each time a sum appears in the last 5 rolls, its weight is multiplied by (1 − 0.34).
- Sevens: the 7 weight is multiplied by `clamp(imbalance + streak, 0, 2)`.
  - `imbalance` is 1 until there are at least as many sevens as seated players. After that it is
    `1 + (1/N − share) / (1/N)`, so a player with more than their share of the sevens rolls fewer.
  - `streak` is −0.4 × count for the seat that rolled the last 7s, and +0.4 × count for everyone else.
  - This applies at every table size, not only 1v1.
- `probabilities(seat)` gives the exact distribution of the next roll. Expectimax chance nodes and features
  both use it (5.3 "the dice model matters").
- The dice state can be derived from public rolls, so views may expose it and `determinize` keeps it as is.
- OpenHex's 1v1 ladder said it used balanced dice, but a few hundred recorded games looked random. Check
  any dice implementation against recorded rolls before trusting it.
- Colonist ranked uses balanced dice (confirmed 2026-11-08), so `colonist_ranked()` sets `dice_mode="balanced"`.
  OpenHex's 4p ladder uses random dice, so its 4p ratings aren't directly comparable.

**Rules to test** (these belong in `test_catan_rules.py`; the full list is in [RULES.md](RULES.md) section 13)
- Longest road is the longest *trail*: no road segment is used twice, but a corner can be visited twice. A
  loop of 6 roads plus a tail of 1 counts as 7. An opponent's settlement or city on a corner cuts the trail
  there.
- Catanatron had two bugs here:
  - #377: a road could extend from an opponent's settlement built on the end of that road.
  - #379, still open: a trail could pass through an enemy building when both of its ends are at that
    building.
- Development cards other than VP cards may be played before the roll, at most one per turn, and never on
  the turn they were bought. OpenHex got the before-roll case wrong for months.
- Friendly robber blocks the whole hex. The robber can't go on any hex touching a player at or below
  `friendly_robber_vp` **public** points, and hidden VP cards don't count (RULES.md section 6).
- Board generation:
  - No 6 or 8 may be next to another 6 or 8 (#344).
  - The number layout must not always start from the same corner (5.4 point 4).
  - Catanatron's #344 fix changed how much randomness board generation used, which broke every seeded
    test. A separate RNG stream for the board avoids this.
- A game that hits `max_turns` with no winner must not break stats code. Catanatron divided by zero here
  (#371). Our `bench` already handles a missing winner.
- OpenHex closes all standing trade offers when any other action is taken. We should decide whether to do
  the same.

**Board coordinates: cube coordinates.** Use cube coordinates in `topology.py` to generate the
adjacency tables.
- Hexes have x + y + z = 0.
- Corners have a sum of 1 or 2, so they form two interleaved lattices.
- An edge is a pair of adjacent corners.

OpenHex uses this scheme. Colonist's wire format (axial hexes, N/S corners, NW/W/SW edges, with rim pieces
labelled against hexes that aren't on the board) maps onto it by position. Keep integer ids for speed and for
the action codec, and add conversions both ways. With these, an OpenHex client and a replay loader can work
out positions with arithmetic instead of hand-written tables.

**Trading**
- **Size.** In human games (HexN's data), 1:1 trades are 63.4%, 1:2 are 28.6%, 2:2 are 4.0%, 1:3 are 2.0% and
  2:3 are 1.2%. So 3 cards per side covers 99% of trades. The action codec needs a fixed limit anyway.
  Proposal: `options["max_trade_cards_per_side"]`, default 3. People make an offer on about 30% of turns.
- **What works: a rules-based shortlist plus a value veto.**
  - HexN's rules trader asks for the card its next build lacks, gives its most-held spare, and prefers the
    partner with the fewest expected points. The value head can only veto. Ranking offers by the value head
    instead lost 2.9–4.2 pp (winner's curse). The veto took its rules bot from 19.5% to 27.6% in 4p.
  - marcoy tried every 1:1, 2:1 and 1:2 trade against each opponent, kept the ones where the critic says
    both sides gain, and proposed the top 3. Two traders against two non-traders won 62–63%.
  - This matches the Q2 rule trader and the later veto network in 5.5.
- **Train with trading off; add trading when playing.**
  - Models trained with trading on came to depend on their own trading style and fell apart against
    humans.
  - Training without trades took about 3 h instead of about 24 h.
  - So training tables should use `max_trade_offers_per_turn = 0`, with trading added at play time.
- **Value.** HexN estimates trading is worth about 20 pp of win chance and has captured about half.
  Modelling when humans accept hasn't helped yet (+0.08 pp, not significant).
- **Bots playing humans need their own caps.** Uncapped networks offer 5–6-card trades every turn, which
  humans find very unpleasant. Bot seats in the web UI need offer caps per turn and per game, separate from
  the training caps.

**Search and training**
- Search adds little and costs a lot.
  - 4p: MCTS-128 on top of the policy gave +5 pp.
  - 1v1: plain MCTS gave +1 pp, not significant. Paired rollouts cut at 8 turns gave +8.8 pp, at about 300×
    the compute.
  - Win rate rises roughly with log(simulations) (catanrl-v2).
  - Keep search out of the training loop.
- Imitation learning is optional. HexN trained from random to near-superhuman. If we do imitate, an
  on-policy method (DAgger) beats supervised training on recorded games.
- One value per seat (HexN's value head) fits our `returns` vector.
- Another way to design actions: give the network each candidate action's features and let it score each
  (state, action) pair. The codec should be able to emit a feature row per legal action as well as an id.
- Hidden information. Two HexN bugs:
  - Its search leaked hidden information, and the honest version won only 45.3% against the leaky one.
  - Its hand sampler gave opponents cards they couldn't hold.

  Stratego's new champion uses self-play plus a learned model of the opponent's hidden pieces for planning.
  That is the same shape as our belief tracker plus `determinize` (5.1).
- Other HexN bugs our harness should catch:
  - A seating bug made a bot score 21.75% against its own copy. The arena should always run a self-play
    control that must come out at 50%.
  - Trades and deals used different approval code in training and live play. Each decision needs a
    single code path.
  - Setup choices were trained one way and served another.

**Evaluation and external arenas**
- **OpenHex** (open-hex.web.app, Apache-2.0) is a community bot ladder with a REST API.
  - 1v1: 15 VP, discard 9, friendly robber, balanced dice.
  - 4p: 10 VP, discard 7, random dice.
  - Elo with K = 32, starting at 1,500. 60 s per action.
  - Corners and edges use cube coordinates.
  - An `arena/openhex.py` client would let any `Bot` get an outside rating without going near Colonist.
    Known problems: the dice and dev-card issues above, and its 4p results ignore trading.
- **HexSet** (hexset.brsm.dev) has an API and an MCP server, with ratings calibrated to Colonist. Its engine
  is GPL, but using its API is fine.
- **Our arena (FR-16)** should follow HexN's practice:
  - paired boards and seat rotation, with 95% CIs over board pairs
  - a self-play control
  - never training against the evaluation opponent
  - predictions written down before each test
  - the code version stamped on every result row
- A fixed rules opponent has a ceiling. Also measure against the network you're trying to beat.

**Colonist data and terms**
- Colonist's terms forbid scraping, using its internal APIs, and using its data to train AI without written
  permission. Colonist sent this to a researcher (Oct 2026), and it takes down public datasets, which is
  likely why the 43k-game and Catan-data datasets are gone. Several accounts running bots on Colonist were
  banned in Oct 2026.
- This affects the Collector, the replay loader if used for training, the human model (5.5) and replaying
  chat deals (5.2). Replaying a user's own game for review is a separate question. Decision 5.
- Other data sources:
  - games from our own web UI, with consent
  - the HexN duel corpus: 105k 1v1 games, HexSet format, balanced dice, no player trades, **CC BY-NC 4.0
    (non-commercial only)**
  - asking twosheep for its custom games

### 5.9 Lessons from the 1v1 leaderboard bots (Nov 9–11, 2026)

Sources:
- Catanatron `#general`, 2026-11-08 to 11-11.
- The weihu.ca post "Building a top-ranked Catan 1v1 bot" (2026-11-09) and its repo `TheWeiHu/colonizing-pig`.
  The repo is public but has **no license**, so read it but copy nothing.

The pig's engine is a 2-player Colonist-rules engine, and it gives a second, independent reading of the
rules we chose.
- It agrees with RULES.md on all of these:
  - 15 VP, discard above 9.
  - The friendly robber blocks the hex: no robber on a hex touching a player with fewer than 3 public
    points, **the mover included**.
  - If every hex is blocked, the robber may go on any other hex, but there is no steal from a protected
    player. This is the same fallback as RULES.md section 6.
  - Balanced dice: reshuffle below 13 cards; recency is linear (1 − 0.34k, floored at 0); the 7 factor is
    `clamp(imbalance + streak, 0, 2)`; other sums don't reset the streak.
- It uses integer weights. Its imbalance term truncates (`200 − 200·mine/sevens`), so its 7 factor can be
  up to 0.01 below the float formula. Keep our float version, which follows Colonist's JS.

Status (2026-11-11):
- Items 1, 2, 4 and 5 are **built**: chance outcomes in `Game`, `observe` on the dice, the unseen pool in
  views and `DevCardTracker`.
- Item 6 is **decided**: all training runs with `hide_bank_cards` on.
- Item 8 belongs to the training repo.
- Item 3 waits for the Catan rules.

What to build or change here:
1. **Explicit chance nodes (built, as per-move chance outcomes; see 4.2).** The pig makes the roll, the steal
   and the dev-card draw their own phases. Each exposes `chance_weights(state)` (the outcomes and their
   integer weights) and `apply_chance(state, outcome)`, next to the legal moves of a player phase. Its
   whole-turn search values every end-of-turn position over "each chance outcome with its odds". Our
   `apply` samples chance internally, so expectimax and paired rollouts can't enumerate outcomes. Proposal:
   - add optional `is_chance(state)`, `chance_outcomes(state) -> [(outcome, weight)]` and
     `apply_chance(state, outcome)`
   - keep `apply` sampling as now, so bots that don't search are unaffected
   - add a conformance check that the sampled outcomes match `chance_outcomes` frequencies
2. **Feeding observed rolls into the dice (built).** The pig's twosheep adapter treated outside rolls as
   draws from its own deck. When a sum's counter was already at 0 it wrapped to 255, which corrupted its
   roll odds for 100 games. `dice.observe(total, seat, pair=None)` is now the one way to feed in a roll
   decided elsewhere: a chance outcome picked by search, the Collector, a replay loader, an OpenHex client
   or live play.
   - It updates the deck, recency and sevens exactly as `roll` does (tested over 200 rolls).
   - It raises `DiceError` and changes nothing if the model gives that roll zero probability: no card of
     that sum is left, that exact pair was already drawn this cycle, or recency or the sevens rule has
     ruled it out. The cause is either a source game that isn't using these dice or a missed roll.
   - `outcomes(seat)` lists only the rolls that can happen, for search.
3. **Golden-trace differential tests.** The pig keeps a canonical one-line `dump()` of a position, its legal
   actions and its chance odds, plus a 221 KB `golden.txt` of such lines that every build must reproduce.
   Do the same for Catan:
   - `tests/golden/catan_*.txt`, from fixed seeds
   - regenerate only on purpose
   - the same file keeps any faster port (5.4) in lockstep
4. **Views carry the unseen pool.** In the pig's view, the deck holds every card the viewer can't see (the
   real deck plus the rival's hand). That gives the exact odds of the viewer's own next draw, and the
   rival's dev cards are "expected from the unseen pool, never read". Catan views should expose
   `unseen_dev_counts` the same way, and `determinize` should sample opponents' dev cards from it.
5. **Public dev-card behaviour is a belief signal.** The pig tracks, from public information only:
   - how long a player has held an old card
   - turns since their last play
   - whether they kept an old card through a turn when the robber sat on their hex

   A card that isn't played under the robber is probably a VP card. All of this can be derived from the
   event log, so it is a belief-tracker feature (5.1), not state.
6. **Hidden-information robustness (decided: all training uses `for_training()`, so `hide_bank_cards` is on).** The pig was tuned on exact resource counts. Against VINCO, which
   hides discards and Year of Plenty picks, it had to estimate hands, and it played worse. Train and test
   with `hide_bank_cards` and with partial event visibility, not only with full counting.
7. **State size.** The pig's whole state is 208 bytes:
   - 54-bit corner sets and 72-bit edge sets
   - a fixed action space of 249 (1v1, bank trades only)
   - a `max_steps` guard of 10,000

   In Python, plain ints used as bitsets give us the cheap `copy()` that search needs. This matters for
   whole-turn search, which copies once per candidate move.
8. **Promotion gate (training repo, not engine).** The pig's agents promoted a challenger at >55% over
   1,000 games. Results were
   56.5% and 57.2% on two machines. That fits our arena plan (5.8): `bench` should get a head-to-head mode
   with paired boards and seat swaps, an SPRT or CI stop, and the code version stamped on each result.

Training notes (training repo, not engine):
- The pig trains its evaluator to rank the search's chosen plan above the alternatives from the same
  decision, on the end-of-turn positions the search actually looked at, and then repeats.
- HexN gets the same kind of result by distillation: play many games with its best policy, train a student
  on them, run self-play until it stalls, and repeat. Search-in-the-loop ExIt has failed for everyone so
  far; the best attempt kept about 1/3 of the search gain.
- HexN's other leads are deeper search (MCTS-4096 under test) and ensembles of differently trained policies.
- 0xBrsm says that in 4p, search gains little after one turn, because opponent modelling dominates.
  Setup placement has the largest effect on win chance per decision, after trading.
- Optimal trading flips about 1 game in 5, and HexN gets about 1 in 10. Once opponents know a bot is
  strong, they stop trading with it and robber it. Train with that in mind.
- 0xBrsm released the HexN duel corpus as 110k games. It is CC BY-NC (5.8).

Colonist terms again: the pig plays openly on Colonist's ladder, and members expect its account to be
banned. Decision 5 is unchanged.

## 6. Writing the Catan rules module

1. Create `src/mayflower_engine/games/catan/` and implement `Game`. Call `require_supported` in `new_game`.
2. Store rule constants as data tables, keep the state as lists and ints, and write `copy()` by hand.
3. Only generate a bounded set of player-trade offers (`max_trade_offers_per_turn`), and make discards and
   Year of Plenty one resource per move (5.3).
4. Store an `EventLog` in the state, log every action (private where a card is hidden), and expose
   `view.events = state.events.view(seat)`.
5. Register the module in `games/__init__.py`.
6. Add `tests/test_catan.py` with `run_all(CatanGame(), GameSettings.standard())` plus position-specific
   rule tests.
7. Run `bench` to get the real NFR-04 number, then write an `RLAdapter`.

## 7. Environment and supply chain

- uv-managed. Python is pinned to 3.12 (`.python-version`) for the widest PyTorch and RL library support.
- `exclude-newer = "7 days"`: uv never installs a release published in the last week.
- The core has no runtime dependencies. The `rl` extra adds numpy and gymnasium; the dev group adds pytest.
- Run `uv audit` after any dependency change, and look up recent incidents before adding a new package.
  Avoid `lightning` 2.6.2 and 2.6.3, which were compromised in April 2026.

## 8. Open decisions

| # | Decision | Owner |
| --- | --- | --- |
| 1 | Robber deals: a later phase, with the promise and option design in 5.2 (decided 2026-11-05); FUNC_SPECS needs to say which phase | Team / FUNC_SPECS |
| 2 | Which learning bots are due in Q1 (I-5), which decides when PyTorch is added | Team |
| 3 | CI on GitHub Actions (uses third-party actions) | Caleb |
| 4 | Rule source of truth (I-12). **Proposed in [RULES.md](RULES.md):** the official rulebooks (6th ed. 2025, with the 5th-ed. Almanac for edge cases) are the base, and Colonist differences are settings used by the presets. Confirmed 2026-11-08: Colonist ranked uses balanced dice, and friendly robber blocks the whole hex | Team |
| 5 | Colonist data: training on Colonist games needs Colonist's written permission. Decide whether to ask, limit the Collector to reviewing a user's own games, or switch sources (5.8) | Team |
| 6 | Trade size cap for the action codec: `options["max_trade_cards_per_side"]`, proposed default 3 (5.8) | Team |
| 7 | ~~Explicit chance nodes~~ **Built 2026-11-11** as optional per-move `chance_outcomes` / `apply_chance` (4.2); Catan must implement them for rolls, steals and dev-card draws | Done |

## 9. File map

```
engine/
├── pyproject.toml                uv project; rl extra (numpy, gymnasium); dev group (pytest); 7-day cooldown
├── uv.lock                       pinned dependency versions
├── .python-version               3.12
├── .gitignore
├── README.md                     setup and layout
├── .github/workflows/ci.yml      pytest + bench smoke test
├── docs/
│   ├── ARCHITECTURE.md           this document
│   └── RULES.md                  base-game rules spec: sources, Colonist settings, rule test checklist
├── src/mayflower_engine/
│   ├── __init__.py               public API re-exports
│   ├── settings.py               GameSettings, presets, require_supported, JSON round-trip
│   ├── game.py                   Game interface (the contract), IllegalMove
│   ├── events.py                 EventLog / EventView: shared append-only log, per-seat visibility
│   ├── dice.py                   random and Colonist balanced 2d6; exact next-roll probabilities (built)
│   ├── belief.py                 BeliefTracker interface: update(event), possible_hands(seat), sample(rng)
│   ├── runner.py                 play_game, GameResult, BotError, MoveLimitExceeded
│   ├── bench.py                  CLI: games/sec, moves/sec, wins by seat (NFR-04)
│   ├── session.py                step-by-step game session for the web UI (start, view, submit, advance)
│   ├── serialize.py              JSON for views, moves and events; readable move descriptions
│   ├── comms/
│   │   ├── intents.py            intent schema: the structured messages bots and humans exchange
│   │   ├── templates.py          intent → text without an LLM
│   │   └── llm.py                LLM phrasing (intent → text) and parsing (text → intent), edge only
│   ├── games/
│   │   ├── __init__.py           registry: GAMES, get_game(name)
│   │   └── catan/
│   │       ├── __init__.py       CatanGame(Game)
│   │       ├── devcards.py       DevCardTracker: unseen dev-card pool, Knight evidence from robber pressure (built)
│   │       ├── constants.py      data tables: resources, costs, dev deck, piece limits, bank size
│   │       ├── topology.py       19 hexes / 54 corners / 72 edges from cube coordinates; integer ids,
│   │       │                     adjacency tables, precomputed masks, cube <-> id conversions
│   │       ├── board.py          layouts (standard, seeded random), numbers, ports, robber start
│   │       ├── state.py          CatanState (flat lists/ints), hand-written copy()
│   │       ├── moves.py          move constructors; fixed move ordering
│   │       ├── rules.py          legal_moves / apply: setup, roll, discard (1 card/move), robber,
│   │       │                     build, dev cards, maritime + player trades, win check
│   │       ├── scoring.py        VP, longest road (incremental), largest army
│   │       ├── views.py          CatanView + view_for + determinize
│   │       ├── belief.py         Catan hand tracker (implements belief.BeliefTracker)
│   │       ├── trades.py         offers, open requests, counter-offers (capped, switchable)
│   │       └── deals.py          robber deals: deal window, promise ledger, enforce option
│   ├── bots/
│   │   ├── __init__.py
│   │   ├── base.py               Bot interface: reset, choose_move, win_probability
│   │   ├── random_bot.py         baseline
│   │   ├── flat_mc.py            benchmark bot (determinize + random rollouts)
│   │   ├── human.py              human seat: its move comes from the session / web UI
│   │   ├── rule_trader.py        rule-based trade proposer and acceptor
│   │   ├── value_bot.py          hand-built value function, 1-ply
│   │   ├── alphabeta.py          expectimax / alpha-beta (I-5)
│   │   ├── ismcts.py             MCTS over determinized states
│   │   ├── ppo/                  policy, training script (needs torch)
│   │   └── alphazero/            network, batched search, self-play loop (needs torch)
│   ├── rl/
│   │   ├── __init__.py
│   │   ├── env.py                SeatEnv (Gymnasium), RLAdapter interface, action masks
│   │   └── catan_adapter.py      Catan action space + feature encoding
│   ├── testing/
│   │   ├── __init__.py
│   │   └── conformance.py        run_all + individual checks every rules module must pass
│   ├── arena/
│   │   ├── tournament.py         seat rotation, many seeds, worker processes (hard time limits)
│   │   ├── elo.py                ratings, leaderboard
│   │   └── openhex.py            client: any Bot plays on the OpenHex ladder for an outside rating
│   └── replay/
│       ├── colonist_loader.py    recording → board + GameSettings
│       ├── replayer.py           recorded actions + recorded dice → engine states
│       └── chat_deals.py         link recorded chat promises to the trades that follow
└── tests/
    ├── test_settings.py
    ├── test_dice.py              balanced dice: reshuffle, recency, sevens, exact probabilities, observed rolls
    ├── test_devcards.py          unseen pool, pass evidence, posterior vs simulation, sampled hands
    ├── test_rl_env.py            Gymnasium checker, masks, forced moves, penalty mode
    ├── test_events.py            EventLog: fork-on-write, visibility, pickling
    ├── test_belief.py            true hand always in the possible set (self-play)
    ├── test_catan_conformance.py run_all(CatanGame(), ...) for 4p and 1v1/15 VP settings
    └── test_catan_rules.py       position tests: distance rule, discards, robber, longest road, ...
```

### 9.1 Dependencies between modules

Arrows mean "imports / calls". Tools sit above the `Game` interface and rules modules plug in below it.
Bots never import a rules module's state.

```
  bench.py ──────┐
  arena/ ────────┼──► runner.py ──► bots/base.py ◄── random_bot, flat_mc, alphabeta, ismcts, ppo, alphazero
  replay/ ───────┤                                    │
  rl/env.py ─────┤                                    │ search bots: determinize, apply, copy
  testing/ ──────┤                                    │
                 ▼                                    ▼
          ┌─────────────────────── game.py (Game interface) ───────────────────────┐
          │  uses: settings.py, events.py, belief.py                               │
          └────────────────────────────────────────────────────────────────────────┘
                 ▲ implemented by
          games/catan/                    (registered in games/__init__.py → get_game("catan"))
```

### 9.2 What happens during one move

```
runner.play_game / rl.SeatEnv
  1. seat  = game.current_player(state)        rules
  2. legal = game.legal_moves(state)           rules (fixed order)
  3. view  = game.view_for(state, seat)        rules → copies public data + own hand + EventView
  4. move  = bot.choose_move(view, legal, t)   bot (may call game.determinize(view) and simulate copies)
  5. check move ∈ legal                        runner (BotError otherwise)
  6. state = game.apply(state, move)           rules → new state, RNG inside, events appended
  7. repeat until game.is_terminal(state); payoff = game.returns(state)
```

## 10. Roadmap by quarter

The goal is a working proof of concept and a usable web UI before any heavy investment in training scale.
The structure is chosen now so later quarters add to it rather than rewrite it.

| Quarter | Engine | Bots and training | Product |
| --- | --- | --- | --- |
| **Q1** | Harness (done), event log (done), Catan rules module (team), integer action list, trade flow, intent schema, belief-tracker interface | Random and flat Monte Carlo bots; a first Gymnasium env on Catan | — |
| **Q2** | Session API, JSON views and moves, human player, robber-deal and intent moves turned on | Rule-based trader; simple value bot; small PPO proof of concept | Web UI: practice against bots, basic review; template and LLM phrasing and parsing proof of concept |
| **Q3** | Vectorized env, Rust port of hot paths with parity tests | Large-scale PPO, search, learned trading, human model, Arena | Table talk and play styles, polish |

Choices made now so that Q3 doesn't need a rewrite:
- integer action list
- flat state with a hand-written copy
- every decision goes through `Game` and `Bot`
- trades and intents are moves in the event log
- views and moves convert to JSON
- one code path for training, evaluation and the web UI

