# Worklog: Catan rules, belief tracker, replay and viewer

**Branch:** `catan-rules` (off `engine-core`) · **Date:** 2026-11-12

This file records each issue that came up while building the Catan rules module, the belief tracker, the
Colonist replay and the viewer: what happened, what was done, and why. Items marked **Team** need a decision
from the team.

## What was built

| Piece | Where | State |
| --- | --- | --- |
| Catan rules (RULES.md) | `games/catan/rules.py`, `state.py`, `board.py`, `topology.py`, `constants.py` | Passes the full conformance suite and 43 rule tests |
| Belief tracker | `belief.py` (interface), `games/catan/belief.py` | The true hand is always among the possible hands in self-play; `determinize` samples from it |
| JSON and readable text | `serialize.py`, `games/catan/jsonio.py`, `games/catan/text.py` | Every move round-trips through JSON; every event has text |
| Colonist loader | `replay/colonist.py` | Loads both Collector event shapes |
| Replay through the rules | `replay/replayer.py`, `python -m mayflower_engine.replay` | 10 of 10 complete recordings replay with no disagreements |
| Viewer | `viewer/`, `python -m mayflower_engine.viewer` | Localhost page for recordings and simulations |

## Rules decisions

1. **Player-trade offers: a short menu for bots, any legal offer accepted.**
   - Issue: people mostly offer one resource type per side, 1:1, 2:1 or 1:2 (Caleb, and HexN's data in
     ARCHITECTURE 5.8). A full menu of every offer would swamp the move list. But recorded human trades
     include mixed offers like 2 wheat + 1 wood for 1 ore, and those have to replay.
   - Action: `legal_moves` lists single-type 1:1, 2:1 and 1:2 offers. `apply` accepts any offer the rules
     allow, up to `options["max_trade_cards_per_side"]` cards (default 10).
   - Why: bots get a small action space that looks like human trading, and no real trade is rejected.
   - **Team:** this is the trade-size question (ARCHITECTURE decision 6). The integer action codec only
     needs to cover the menu.
2. **Discards and Year of Plenty are one card per move, in resource order, and never dead-end.**
   - Issue: requiring non-decreasing resource order (ARCHITECTURE 5.3) can trap a player. For example,
     discarding ore first and then holding only brick leaves no legal move.
   - Action: a resource is offered only if enough cards of it and of later resources remain to finish.
   - Why: every discard set is still reachable exactly once, and the move list is never empty.
3. **Road Building is playable only if at least one road can be placed; Year of Plenty only if the bank has
   a card.**
   - Issue: the rules say to place "as many as you can" but don't say whether a card that does nothing can
     be played.
   - Action: such a card isn't listed as playable.
   - Why: it avoids empty phases. Revisit if a recording shows Colonist allowing it.
4. **The robber move and the steal are one move, `("robber", hex, victim)`.**
   - Victims with no cards are never offered. This is the same as the rules' "you get nothing", with less
     branching (RULES.md 6).
5. **Friendly robber also protects the player moving it.** This matches the colonizing-pig engine
   (ARCHITECTURE 5.9). RULES.md says "a player with ... points" without excluding the mover.
6. **Winning:** checked only for the turn player, never during setup. A player who reaches the target on
   someone else's turn wins at the start of their own turn (RULES.md 11).
7. **Longest road with an enemy building on a loop (Catanatron #379).**
   - Rule as built: an opponent's building splits the corner into separate ends.
   - So a loop of 6 with a tail of 1, all meeting at an enemy settlement, counts 6, not 7.
   - Tested in `test_longest_road_cannot_pass_through_an_enemy_building`.
8. **RNG streams.** Dice, the development deck and steals each have their own stream (`state.Streams`). The
   board and the first seat use streams seeded from the game seed. So the same seed gives the same dice even
   when players act differently (ARCHITECTURE 5.4 point 5).
9. **Harbor slots are approximate.** Random boards put the 9 harbors on coastal edges spaced 3, 3, 4 around
   the island. The beginner board's harbor types are in a plausible order but **not checked against the
   printed map**. Replays use Colonist's own harbor positions, so this only affects simulated games.
10. **The spiral number layout never needed a reshuffle.** In 2,000 seeded boards the rulebook sequence
    never put two reds side by side, even with the desert skipped. The reshuffle in `random_board` is only a
    safety net.

## Belief tracker

- **Approach.** The tracker keeps weighted *worlds*, one full assignment of every hand, rather than one
  count per player. Public events change every world the same way. A steal the viewer didn't see branches
  each world by resource, weighted by the victim's holdings. Worlds an event makes impossible are dropped:
  an unaffordable build, an accepted trade the player can't pay, a Monopoly count that doesn't match.
  Identical worlds are merged.
- **Comparison with glasperfan/explorer (no license, so ideas only).** Explorer keeps one count per player
  and per resource, plus a list of unresolved steals, and settles them with two hand-coded rules:
  - a spend the player couldn't otherwise afford resolves a steal
  - a victim at 0 of a type rules that type out

  Both fall out of the world model automatically, and it also gives exact probabilities and samples for
  `determinize`. Explorer has bugs that freeze its table: an array is compared to a number, and an error
  aborts the update loop. We took its display idea: opponent hands in the viewer show a count and a range.
- **Bank.** The bank is tracked from public events, so it is exact even with `hide_bank_cards`.
  `determinize` uses it.
- **Cap.** Worlds are capped at 4,096, keeping the most likely. `tracker.truncated` reports when that
  happens. It wasn't reached in any test or replay.
- **Speed.** `determinize` reuses a cached tracker per (seat, event stream) and feeds it only the new
  events. Without this, the determinize conformance check was quadratic in game length.

## Colonist recordings: what the data showed

1. **Enums worked out from the recordings, beyond PAYLOADS.md.**
   - Development cards: 13 = Monopoly (always followed by log type 86), 14 = Road Building (followed by two
     free road placements, log type 4).
   - Log type 14 = "you stole X from playerColor"; type 15 = "playerColor stole X from you"; type 1 = bought
     a development card; type 11 with `pieceEnum` 5 = robber placed.
   - Harbor type 1 = 3:1; types 2–6 = the 2:1 harbor of Colonist resources 1–5.
   - End-of-game `victoryPoints` keys: 0 = settlements, 1 = cities, 2 = VP cards, 3 = Longest Road,
     4 = Largest Army. The winner's adds up to exactly 10.
   - **Team:** add these to `collector/PAYLOADS.md`. I didn't edit the collector repo.
2. **Dice: ranked games here look like random dice, not balanced.**
   - Every recording was checked against our balanced-dice model.
     - The one game with `diceSetting: 1` (a casual game) had 0 rolls the model calls impossible.
     - Every `diceSetting: 0` game, including all the ranked ones (`eloType` 4), had 4–10.
   - So `diceSetting` 1 = balanced and 0 = random, and the ranked games recorded here used random dice.
   - Action: the loader picks the dice model from `diceSetting`.
   - **Team:** this contradicts the `colonist_ranked()` preset ("ranked uses balanced dice, confirmed
     2026-11-08"). I left the preset alone. Check which ranked mode these games were.
3. **Replay results (Caleb's Downloads, 2026-11-12):**

   | Recording | Result |
   | --- | --- |
   | 10 complete games (Oct 11 – Nov 6, including `game_10_20_26.json`) | Replay through our rules with **0 errors, 0 mismatches**. Every hand size after every diff, the recorder's exact hand, all production, Monopoly counts, final points and the winner agree |
   | `colonist-2026-10-25T03-02-04…` | Can't replay: 4 sequence gaps, about 150 messages lost, including part of setup (a v0.3.0 capture problem). The replay stops after 10 errors and the summary shows the gaps |
   | `colonist-2026-10-21T00-07-41…` | No board snapshot (capture started mid-game). Rebuilding the board from payouts isn't implemented, so it's skipped with a message |
   | 5 files (`…10-11T21-12…`, `…10-20T04-09…`, both `…10-20T04-50…`) | No game messages, so skipped |

4. **Hidden information in replays.**
   - **Opponents' development cards** are assigned in a first pass. Each play gets the earliest unplayed buy
     from an earlier turn, and VP cards are taken from the final VP breakdown. Cards never shown are guessed,
     preferring non-VP cards; 0–4 per game.
   - **Hidden steals between opponents** are choice points. A later failure backtracks through them, most
     likely first; 0–55 backtracks per game, all resolved.
   - **Monopoly counts** also trigger backtracking. One game needed it: a wrong steal guess showed up later as
     9 vs 8 grain.
   - The viewer never shows these guesses as fact. Opponent hands show a count plus the belief tracker's range.
5. **Unexecuted trade offers are not replayed** (log types 117 and 118). Only executed trades (log type 115)
   become offer, responses, confirm. Replay settings lift the offer cap so a turn with many trades isn't
   rejected.
6. **Longest Road and Largest Army log entries aren't compared move by move.** They're checked through the
   final points, which matched in every game.

## Tooling issues

1. **No visual check of the viewer page.**
   - A headless Brave screenshot crashed its network service, and the retry needed a sandbox flag that the
     permission system blocked.
   - Action instead:
     - `node --check` on the page script
     - the drawing and panel code run against real frame data (a recording and a simulation) with a
       stubbed DOM, with no errors
     - every server route tested over HTTP
   - **Caleb:** open `uv run python -m mayflower_engine.viewer` and check the board looks right.
2. **Speed.**
   - Random 4-player games average about 4,200 moves, mostly trade offers and responses, at 1.7 games/s
     (7,000 moves/s).
   - The conformance suite runs on turn-capped games, because full games make the pickling checks take
     minutes.
   - Nothing has been optimised yet. Turning trading off (`max_trade_offers_per_turn=0`, as planned for
     training) cuts game length a lot.
3. **Tests can't use real recordings.**
   - They're private (usernames, reconnect tokens) and the repo ignores `*.json`.
   - `tests/colonist_fake.py` writes engine games in Colonist's wire format, and the replay tests check that
     those replay exactly.
   - `MAYFLOWER_RECORDINGS=<folder>` also runs every real recording in that folder.

## Counter-offers and chat (second pass, same day)

1. **Counter-offers.**
   - Flow: after an offer, each other player in turn accepts, rejects, or counters with changed terms, once
     per offer. The turn player then trades with an acceptor, takes a counter, or cancels. A new offer after
     that is the counter to a counter, so a negotiation goes back and forth until `max_trade_offers_per_turn`
     runs out.
   - Settings: on by default; `options["counter_offers"] = False` turns counters off.
   - Bots' menu: the same single-type 1:1, 2:1 and 1:2 sizes as offers. `apply` accepts any legal counter.
   - Terms are always written from the turn player's side (`give` = what the turn player gives), the same as
     offers.
   - Hidden information: a counter is listed only if the *responder* can pay, which they know. Whether the
     *turn player* could pay isn't checked when the counter is made, because that would reveal the turn
     player's hand. Instead `take_counter` is listed only if the turn player can pay.
   - Belief tracker: a counter shows that its sender holds the cards it would hand over.
   - Cost: random games are about 12% longer (4,700 moves vs 4,200), at 2.0 games/s.
2. **Chat.**
   - `CatanGame.say(state, seat, text, intent=None)` adds a public `("chat", seat, turn, turn_player, text,
     intent)` event. It records who spoke, on which turn and whose turn it was.
   - It isn't a move. Any seat can talk at any time, out of turn too, and chat never fills bots' move lists
     or changes legal moves.
   - `intent` is room for the structured reading bots will use (ARCHITECTURE 5.5).
   - Messages are capped at 500 characters.
3. **Chat in recordings.**
   - The loader reads `gameChatState` (player messages only), decodes HTML entities and places each message
     where it arrived among the game actions. The replay applies it with `say`, and the viewer shows chat
     lines in the log in italics.
   - Issue: a chat message between a robber move and its steal broke the replay's lookahead, which stopped at
     the first unrelated entry. Action: lookahead skips chat. All 10 complete recordings replay clean again,
     chat included.
4. **Colonist's own counters aren't replayed yet.** Trades executed after a counter replay correctly, as
   offer → accept → confirm. Offers and counters that never executed (log types 117/118, `tradeState`) are
   still skipped. They're worth adding for trade-model training data.
5. **Golden traces: dropped (Caleb, 2026-11-12).** The seed already fixes the board, the first player and
   every random stream (dice, deck, steals), and bots seed their own randomness from it. So a game is
   reproducible from (seed, settings, moves). The real-recording replay test is the regression check.
6. **Training note.** ARCHITECTURE 5.8: Colonist's terms forbid training AI on its data, chat included,
   without written permission. Reviewing your own games is a separate question (decision 5).

## Trade model support (third pass, same day)

1. **Up to 5 cards a side (Caleb).**
   - `DEFAULT_MAX_TRADE_CARDS_PER_SIDE` is now 5; replays lift it to 19.
   - There are 251 piles of 1–5 cards and **10,750** trades with no resource on both sides
     (`trades.ALL_TRADES`).
   - Bots' move menu stays small. A trade model scores the full set in a batch, and `apply` accepts any of
     them.
2. **Trade features** (`trades.trade_features`, 61 named columns).
   - Covers:
     - the cards on each side and the give/get ratio
     - each resource's scarcity on this board (production pips relative to the average, robber hex
       excluded), so a rare resource carries a premium
     - each side's production of the resources involved
     - what each side can build before and after the trade
     - whether the partner can pay (from the belief tracker)
     - points, the leader and the points gap
     - bank rates and bank stock
   - Only what the viewer knows is used. Opponents' hands come from the belief tracker.
   - Speed: about 24,000 rows/s in Python, so a full 10,750-trade set takes about 0.45 s. Fine for building
     data; the training repo should vectorize it for play.
3. **Negotiation history.** `trades.negotiations(events)` for engine games and `GameRecord.negotiations` for
   recordings. Both use the same shape. Each offer and counter has every response and an outcome: traded,
   countered, cancelled, no takers, or not taken.
   - Colonist's `tradeState.activeOffers` holds the whole negotiation:
     - an id, the creator, offered and wanted cards
     - `playerResponses`: 1 = accepted, 2 = declined, 0 = not yet
     - `counterOfferInResponseToTradeId` on counters
   - Results from Caleb's recordings: 407 offers and counters. All 85 executed trades matched an offer, and 9
     of them were counters taken instead of the original. Sizes (give:get): 261 1:1, 94 2:1, 28 1:2, 8 2:2,
     and a few 3:1, 4:1 and 5:1.
   - Issue: Colonist marks a counter's author as accepting it and never records the turn player's acceptance.
     Action: drop the self-response and record the partner as accepting when the trade executes.
   - **Correction: these aren't gift offers (Caleb: Colonist has no gift trades).** 7 offers looked
     one-sided because the loader dropped card code **9**, which is Colonist's "?" card. They are **open
     requests**: "1 wood for anything?" or "what do you want for brick?".
     - Action: negotiation entries now carry `open_give` / `open_get` (how many "?" cards) and
       `open_request`.
     - Result: all 7 were declined and none executed, so replays are unaffected.
     - Engine: an open request fits the counter flow. Responders can't accept a "?", only counter with
       concrete terms. Not built yet (`options["open_requests"]`, ARCHITECTURE 5.5).
4. **A bug I introduced and fixed.** Adding the negotiation parsing deleted the line that updates the
   recorder's known development cards. Two quick buys then got the wrong card, and the synthetic replay tests
   caught it.

## Not done (left for later)

- Open requests in the engine (an offer with "?" cards that responders answer only by countering), robber
  deals and intent messages (`options` hooks exist; ARCHITECTURE 5.5).
- Replaying Colonist's unexecuted offers and counters.
- A bot hook for speaking (for example `Bot.speak(view)`), so the runner and the web UI can collect bot
  chat.
- The integer action codec and a Catan `RLAdapter` (they wait on decision 6).
- Rebuilding the board for recordings without a snapshot.
- Bumping the collector's schema string. Two event shapes share `colonist-session-collector/v1`; the loader
  handles both.
