# Catan Base Game Rules (engine spec)

**Status:** reference for `games/catan` and `test_catan_rules.py` · **Updated:** 2026-11-08

This is the rule set the Catan rules module implements. Each rule cites its source. Where sources differ, the
**Engine** line says what we do and which setting changes it.

## Sources and precedence

| Tag | Source | Use |
| --- | --- | --- |
| **R20** | *Catan Game Rules & Almanac*, 5th ed. (catan.com, 2020 PDF; rules dated 1 Jan 2015) | Primary. The Almanac covers edge cases the 6th edition drops. |
| **R25** | *CATAN – The Game*, 6th ed. rulebook (catan.com, 2025, v6.250401) | Current edition. Wins where it states a rule more clearly. |
| **COL** | Colonist.io rules page | Online defaults. Differences become `GameSettings`, never the base rules. |
| **RD** | r/boardgames rules summary thread (2014) | Not authoritative. Listed only where it contradicts the rulebook, so nobody copies the error. |

Precedence: R25 ≥ R20 > COL > RD. Colonist differences are opt-in settings, set by the `colonist_ranked()` and
`one_v_one()` presets (resolves ARCHITECTURE decision 4, I-12).

The rules are the same in substance across editions. R25 only renames two things:
- *Year of Plenty* becomes **Invention**.
- *Longest Road* becomes **Longest Route**.

We keep the older names in code, since the replay data and the community use them.

## 1. Components

| Item | Count | Source |
| --- | --- | --- |
| Terrain hexes | 19: 4 forest (lumber), 4 pasture (wool), 4 fields (grain), 3 hills (brick), 3 mountains (ore), 1 desert | R20, R25 |
| Number tokens | 18: one each of 2 and 12; two each of 3, 4, 5, 6, 8, 9, 10, 11; no 7 | R20 |
| Harbors | 9: 4 generic 3:1 and one 2:1 per resource | R20, COL |
| Resource cards | 95: 19 of each resource | R20, R25, COL |
| Development cards | 25: 14 Knight, 5 Victory Point, 2 Road Building, 2 Year of Plenty, 2 Monopoly | R20, R25, COL |
| Pieces per player | 15 roads, 5 settlements, 4 cities | R20, R25, COL |
| Awards | Longest Road (2 VP), Largest Army (2 VP) | R20, R25 |

- Resources: `brick, lumber, wool, grain, ore`. Colonist calls lumber "wood" and grain "wheat".
- Costs:
  - road: brick + lumber
  - settlement: brick + lumber + wool + grain
  - city: 3 ore + 2 grain
  - development card: ore + wool + grain

## 2. Board setup

- **Fixed beginner board:** the R20/R25 starting map. Used for tests and the tutorial.
- **Variable board** (R20 "Set-up, Variable", R25 "Variable Setup"):
  1. Place the terrain hexes at random. The robber starts on the desert.
  2. Place the harbors at random on the 9 frame harbor slots. Shuffling the frame pieces also moves the slots
     (R20), but the engine keeps the standard slots.
  3. Number tokens, either way:
     - **Spiral (default):** start at a random outer corner and place the tokens in A–B–C order,
       counter-clockwise toward the center, skipping the desert. The standard sequence never puts 6 and 8 next
       to each other.
     - **Random:** place the tokens at random, then swap until no red number (6 or 8) is next to another red
       number (R20).
- **Engine:** `options["number_layout"]` takes `"spiral"` (default) or `"random"`.
  - Pick the spiral start corner from the board RNG stream. Catanatron always started from the same corner, so
    the same numbers always landed in the same place (ARCHITECTURE 5.4 point 4).
  - Test: no 6 or 8 next to another 6 or 8, in either mode.

## 3. Initial placement (snake draft)

- Players roll the dice and the highest roll goes first (R20, R25). **Engine:** the first seat comes from the
  setup RNG stream.
- Round 1, clockwise from the first player: each player places 1 settlement and 1 road touching **that**
  settlement.
- Round 2, in reverse order (the last player goes first; the first player places last): each player places 1
  settlement and 1 road touching **that** settlement. The two settlements don't need to connect.
- The Distance Rule applies to both settlements. Initial settlements don't need a road.
- Starting resources: 1 card for each terrain hex next to the **second** settlement, none from the desert
  (R20, R25, COL).
- Then the first player starts turn 1 with the roll phase.

## 4. Turn structure

R25 makes official the "Combined Trade/Build Phase" that R20 recommends for experienced players. Colonist plays
it the same way.

1. **Before the roll (optional):** play 1 development card.
2. **Roll** (required). Production, or the 7 sequence (section 6).
3. **Action phase**, in any order and as many times as wanted: trade with players, trade with the bank, build,
   buy development cards, and play 1 development card (if none was played before the roll).
4. **End turn.** Play passes clockwise.

- Trading and building are not allowed before the roll. Only a development card may be played then.
- You may use a harbor on the same turn you build the settlement there (R20).

## 5. Production

- When the roll is not 7, every hex with that number produces, unless the robber is on it.
- Each adjacent settlement gets 1 card and each adjacent city gets 2, for every player (R20, R25).
- **Bank shortage** (R20, R25):
  - If the supply can't cover everyone's share of a resource, nobody gets that resource this turn.
  - Exception: if only **one** player is owed that resource, they get whatever is left.
  - Other resources are unaffected.
  - The same applies to Year of Plenty: you take what the supply holds.
- **Engine:** production goes resource by resource, and the shortage check is per resource.

## 6. Rolling a 7 and the robber

On a 7, no hex produces. Then, in this order (R20 Almanac, R25):

1. **Discard.** Every player with **more than** `discard_limit` resource cards (default 7, so 8 or more)
   chooses and discards half, rounded **down**. 9 cards means discarding 4.
   - Development cards don't count toward the limit (R25).
   - **Engine:** one card per move (ARCHITECTURE 5.3), seats in turn order starting with the roller.
2. **Move the robber.** The roller must move it to a **different** hex (the desert is allowed). It can't stay
   where it is.
3. **Steal.** The roller takes 1 random resource card from an **opponent** with a building next to the new hex.
   If there are several, the roller chooses. If the chosen player has no cards, nothing is taken. Development
   cards can't be stolen (R25).

A **Knight** does steps 2 and 3 but not step 1 (R20, R25).

**Engine choices** (rules silent or Colonist-specific):
- If no opponent with cards borders the hex, the steal is skipped. A victim with no cards is never offered.
  This is the same outcome as "you get nothing" with less branching, and it's what Colonist does.
- **Friendly robber** (`friendly_robber`, COL option; confirmed by the team 2026-11-08): **the hex is
  blocked.** Nobody may place the robber on a hex that touches a building of a player with
  `friendly_robber_vp` (default 2) or fewer **public** points. Hidden VP cards don't count.
  - This applies to both a rolled 7 and a Knight.
  - Because the hex is blocked, the steal needs no separate rule. Every player next to a legal hex is a legal
    victim.
  - Edge case the rules don't cover: if no hex other than the robber's current one is legal, the engine lets
    the robber move to any other hex, but with no steal from protected players. Check this against a Collector
    recording if it ever comes up.

**RD error:** the Reddit summary puts the discard *after* the robber move. The rulebook puts it first, and the
order matters (cards discarded can't be stolen).

## 7. Trading

**Domestic trade** (R20, R25, COL):
- Only between the turn player and one other player. Other players may not trade with each other.
- Non-turn players may propose or counter-propose to the turn player (R20, R25). This maps to
  `options["counter_offers"]` and open requests in ARCHITECTURE 5.5.
- Any number of cards on each side, but:
  - no gifts (each side gives at least 1 card)
  - no like-for-like (the same resource can't be on both sides)
  - no development cards
- **Engine:** offers per turn are capped by `max_trade_offers_per_turn`, and cards per side by
  `options["max_trade_cards_per_side"]` (proposed default 3; ARCHITECTURE decision 6). These caps are engine
  limits, not rules.

**Maritime trade**, on your own turn only:
- 4:1 is always available.
- 3:1 needs a building on a generic harbor.
- 2:1 needs a building on that resource's harbor.
- The resource received must be different from the one given. A 2:1 harbor gives no better rate for other
  resources (R20).
- Multiples are allowed (4 ore at a 2:1 ore harbor for 2 cards). **Engine:** one exchange per move.

## 8. Building

| Piece | Placement | Source |
| --- | --- | --- |
| Road | An empty edge connected to your own road or building. It **may not continue past an opponent's building**: a road can't start from the far side of an intersection held by another player. Coastal edges are fine. | R20, R25 |
| Settlement | An empty intersection that meets the **Distance Rule** (all 3 neighbouring intersections empty, including your own buildings) and touches at least one of your roads. | R20, R25 |
| City | Replaces one of your settlements, which goes back to your supply. | R20, R25 |
| Development card | Draw the top card. You can't buy one when the deck is empty. Cards stay hidden. | R20, R25 |

- Piece limits are hard. With all 5 settlements on the board, you need a city upgrade to free one up.
- Road Building places 2 free roads by normal rules. **Engine:** if you have fewer than 2 roads left, or fewer
  than 2 legal edges, you place as many as you can.

## 9. Development cards

- Play at most **1** non-VP development card per turn, before the roll or during the action phase (R20, R25,
  COL).
- You can't play a card bought this turn.
- Victory Point cards are never "played". They count toward your total and are revealed to win. That includes
  any number of them, and ones bought this turn (R20, R25).
- Card effects:
  - **Knight:** move the robber and steal (section 6 steps 2–3). The knight stays face up and counts toward
    Largest Army.
  - **Road Building:** 2 free roads (section 8).
  - **Year of Plenty / Invention:** take any 2 resources from the supply (the same or different), limited to
    what the supply holds.
  - **Monopoly:** name one resource; every other player gives you all of it.
- **RD error:** one Reddit commenter thought only Knights can be played before the roll. Any development card
  can (R20, R25).

## 10. Awards

**Longest Road** (R20 Almanac, R25):
- Goes to the first player with a continuous road of **at least 5** segments. Another player takes it only by
  having a **strictly longer** one. A tie leaves it with the holder (COL FAQ agrees).
- Length is the longest **trail**: a path that uses no road segment twice, though it may pass an intersection
  twice. Only the longest single branch counts (R20 Illustration I).
  - Example: roads A–B, B–C, C–D, D–E, E–F, F–G, G–B (a loop of 6 with a tail of 1) count as **7**.
- An opponent's settlement or city on an intersection **breaks** the trail there. Your own buildings don't.
- **When a road is broken** (R20 Almanac "Special Case"; R25 is vaguer, so we follow R20):
  - If the holder is still tied for longest, they keep the card.
  - If the holder is no longer longest and **one** player is now strictly longest with 5 or more, that player
    takes it.
  - If two or more players tie for the new longest, or nobody has 5 or more, the card is set aside. It returns
    when exactly one player has the longest road of 5 or more.
- **Engine:** recompute award ownership after every road and settlement placement, not only the mover's own
  network.

**Largest Army** (R20, R25): goes to the first player with **3** played knights. Another player takes it only
with **strictly more**. Knights are never lost, so this card is never set aside.

## 11. Winning

- You win when you have `vp_to_win` (default 10) or more points **during your own turn**. The game ends
  immediately (R20, R25).
- Points come from:
  - settlement: 1
  - city: 2
  - Longest Road: 2
  - Largest Army: 2
  - each VP card in hand: 1, counted even if not yet revealed
- If you reach the target on someone else's turn (for example, you get Longest Road because their settlement
  broke the holder's road), you win **at the start of your next turn**, before the roll (R20 "you must wait
  until your next turn"; R25 "at any point during your turn").
- **Engine:**
  - Check for a win after every action by the turn player and at the start of every turn.
  - Never end the game on another player's turn. That was a real Catanatron bug (ARCHITECTURE 5.4 point 10).

## 12. Colonist and variant settings

| Rule | Rulebook | Colonist | Setting |
| --- | --- | --- | --- |
| Discard threshold | more than 7 | configurable (1v1: more than 9) | `discard_limit` |
| Friendly robber | none | option (on in 1v1, at 2 public VP); blocks the whole hex | `friendly_robber`, `friendly_robber_vp` |
| Dice | 2d6 | random or balanced; **ranked uses balanced** (4p and 1v1) | `dice_mode` (`dice.py`) |
| Bank counts visible | yes (open stacks) | option to hide (then every bank count is private: resources and dev cards left) | `hide_bank_cards`; always on for training (`for_training()`) |
| VP target | 10 | configurable (1v1: 15) | `vp_to_win` |
| Players | 3–4 | 2–4 (more with expansions) | `num_players` |
| Player trading in 1v1 | n/a | allowed, rarely used; corpora disable it | `max_trade_offers_per_turn` |
| Turn timer | none | yes | not an engine rule; the runner's time limit |

## 13. Test checklist (`test_catan_rules.py`)

Each line is one test against a hand-built position.

Setup and board
- [ ] Setup order is 0,1,2,3,3,2,1,0. Starting resources come only from the second settlement; the desert
  gives none.
- [ ] Setup roads must touch the settlement just placed.
- [ ] The Distance Rule counts your own settlements as well as opponents'.
- [ ] No 6 or 8 is next to another 6 or 8 in either number layout, and the spiral start corner varies with the
  seed.

Rolling and the robber
- [ ] Before the roll, the only legal moves are rolling and playing a development card. Trading and building
  are not.
- [ ] A 7 with 8 cards means discarding 4; 9 cards means discarding 4; 7 cards means no discard. With
  `discard_limit=9`, 10 cards means discarding 5.
- [ ] Development cards don't count toward the discard threshold and can't be stolen.
- [ ] The robber can't stay on its hex. The desert is legal.
- [ ] A Knight doesn't trigger discards.
- [ ] Friendly robber: a hex touching a player at or below the threshold isn't a legal robber move, for
  either a 7 or a Knight. Only public points count: a player with 2 board points and a hidden VP card is still
  protected.

Production and the bank
- [ ] A hex under the robber doesn't produce.
- [ ] Bank shortage: two players owed ore and too little in the supply means neither gets any. One player owed
  ore gets what's left.

Building and trading
- [ ] A road can't continue past an opponent's settlement (Catanatron #377).
- [ ] Piece limits are enforced: no sixth settlement until a city frees one up.
- [ ] No like-for-like trades, gifts, development card trades, or trades between two non-turn players.
- [ ] A 2:1 harbor applies only to its own resource.

Development cards
- [ ] Only 1 non-VP card per turn, never one bought this turn. VP cards bought this turn count for the win.
- [ ] Year of Plenty and Monopoly behave correctly when the bank is short or a player has none of the resource.

Awards and winning
- [ ] Longest road counts a trail: the loop-with-tail example gives 7.
- [ ] Longest road can't pass through an enemy building, including when both ends of the trail are at that
  building (Catanatron #379).
- [ ] Longest road break: the holder keeps the card when still tied; it moves to a strictly longest player;
  it's set aside when others tie or nobody has 5 or more.
- [ ] Largest army transfers only on strictly more knights.
- [ ] A player who reaches 10 points on someone else's turn wins at the start of their own turn, not before.
