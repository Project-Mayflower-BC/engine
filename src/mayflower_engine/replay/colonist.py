"""Load a Colonist Collector recording into a board, settings and action list.

Input: the Collector's JSON export (`schema: colonist-session-collector/v1`).
Two event shapes exist under that one schema name (collector v0.1-0.3 and
v0.4); both carry the decoded WebSocket body under `decoded` (sometimes wrapped
in `{"value": ...}`), which is all this loader reads.

From the game channel (`id: "130"`) it takes:
- the board snapshot (message type 4): hexes, corners, edges, harbors, settings,
  seat order, the recording player's colour;
- the state diffs (type 91): new game-log entries, map changes and hand counts;
- the result (type 45): winner and each player's final VP breakdown.

Each log entry becomes one `Action` (see ACTION KINDS below). Board positions
of builds come from the map changes in the same diff. Hand counts from each
diff are kept as checkpoints so the replay can compare its state with
Colonist's. Enum meanings come from collector/PAYLOADS.md plus checks done
while writing this module (docs/WORKLOG.md).

Nothing here applies Catan rules; replay/replayer.py does that.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..games.catan.board import Board, make_board
from ..games.catan.constants import BRICK, DESERT, GENERIC, GRAIN, LUMBER, ORE, WOOL
from ..games.catan.devcards import KNIGHT, MONOPOLY, ROAD_BUILDING, VICTORY_POINT, YEAR_OF_PLENTY
from ..games.catan.topology import CORNER_ID, EDGE_ID, HEX_ID
from ..settings import GameSettings

# Colonist resource / hex enum -> ours. 0 is the desert (hex) or a hidden card.
COLONIST_RESOURCE = {1: LUMBER, 2: BRICK, 3: WOOL, 4: GRAIN, 5: ORE}
COLONIST_TERRAIN = {0: DESERT, **COLONIST_RESOURCE}
# Harbor types: 1 is 3:1; 2..6 are the 2:1 harbors of resources 1..5 (checked
# against bankTradeRatiosState after builds on harbors).
COLONIST_PORT = {1: GENERIC, **{k + 1: v for k, v in COLONIST_RESOURCE.items()}}
# Development cards: 10 is a hidden card.
COLONIST_DEV = {11: KNIGHT, 12: VICTORY_POINT, 13: MONOPOLY, 14: ROAD_BUILDING, 15: YEAR_OF_PLENTY}
PIECE_ROAD, PIECE_SETTLEMENT, PIECE_CITY, PIECE_ROBBER = 0, 2, 3, 5
# In trade offers, 9 is the "?" card: an open request ("1 wood for anything?",
# "what do you want for brick?"). Colonist has no gift trades.
ANY_CARD = 9

# ACTION KINDS (Action.kind and its data):
#   setup_settlement   {"where": corner}          a free settlement (setup)
#   place_road         {"where": edge}            a free road (setup or Road Building)
#   build              {"piece": "road"|"settlement"|"city", "where": id}
#   roll               {"total", "pair"}
#   discard            {"cards": [resource, ...]}
#   robber             {"hex": id}
#   steal              {"thief", "victim", "card": resource or None if hidden}
#   buy_dev            {"card": dev card or None if hidden}
#   play_dev           {"card": dev card}
#   year_of_plenty     {"cards": [resource, ...]}
#   monopoly           {"resource", "amount"}
#   bank_trade         {"give": [resource, ...], "get": [resource, ...]}
#   player_trade       {"partner", "give": counts5, "get": counts5}   seat gives `give`, gets `get`
#   gain               {"cards": counts5, "setup": bool}               checked, not applied (production is automatic)
#   award              {"award": "longest_road"|"largest_army", "holder": seat}  checked
#   shortage           {...}                                           informational
#   chat               {"text"}                                        a chat message, placed where it arrived


class LoadError(ValueError):
    """The recording can't be loaded (no game, no snapshot, unreadable)."""


@dataclass
class Action:
    index: int  # game-log index in Colonist
    sequence: int  # server sequence of the diff it arrived in
    kind: str
    seat: int | None
    data: dict[str, Any] = field(default_factory=dict)

    def __repr__(self) -> str:
        return f"Action(#{self.index} seat={self.seat} {self.kind} {self.data})"


@dataclass
class Checkpoint:
    """Colonist's view after a diff: hand sizes per seat, the recorder's exact hand."""

    after_action: int  # number of actions applied when this was observed
    sequence: int
    hand_sizes: dict[int, int]
    own_hand: tuple[int, ...] | None


@dataclass
class GameRecord:
    path: str
    extension_version: str | None
    settings: GameSettings
    board: Board
    colors: tuple[int, ...]  # seat -> Colonist colour
    names: tuple[str, ...]
    me: int | None  # the recording player's seat
    actions: list[Action]
    checkpoints: list[Checkpoint]
    winner: int | None
    final_vp: dict[int, dict[str, int]]  # seat -> Colonist's VP breakdown at the end
    final_vp_cards: dict[int, int]
    colonist_settings: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    unknown_log_types: dict[int, int] = field(default_factory=dict)
    # Every player-trade offer and counter, with responses and outcome (see negotiations below).
    negotiations: list[dict] = field(default_factory=list)

    def seat_of(self, color: int) -> int:
        return self.colors.index(color)


def _decoded(event: dict) -> Any:
    dec = event.get("decoded")
    if isinstance(dec, dict) and "value" in dec and "id" not in dec:
        dec = dec["value"]
    return dec


def game_messages(recording: dict) -> list[dict]:
    """The game channel's `data` objects, in recorded order."""
    out = []
    for e in recording.get("events", []):
        dec = _decoded(e)
        if isinstance(dec, dict) and dec.get("id") == "130" and isinstance(dec.get("data"), dict):
            out.append(dec["data"])
    return out


def _counts(cards: list[int]) -> tuple[int, ...]:
    c = [0] * 5
    for x in cards:
        c[COLONIST_RESOURCE[x]] += 1
    return tuple(c)


def _merge(base: dict, diff: dict) -> None:
    """Colonist diff semantics: objects merge, arrays and scalars replace."""
    for k, v in diff.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v


def load(path: str | Path) -> GameRecord:
    path = Path(path)
    try:
        recording = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise LoadError(f"{path.name}: can't read JSON ({e})") from e
    schema = recording.get("schema") if isinstance(recording, dict) else None
    if not str(schema or "").startswith("colonist-session-collector/"):
        raise LoadError(f"{path.name}: not a Collector export (schema {schema!r})")
    return parse(recording, str(path))


def parse(recording: dict, path: str = "<memory>") -> GameRecord:
    msgs = game_messages(recording)
    warnings: list[str] = []
    snaps = [i for i, m in enumerate(msgs) if m.get("type") == 4]
    if not msgs:
        raise LoadError("no game messages in this recording (lobby only, or capture started after the game)")
    if not snaps:
        raise LoadError("no board snapshot (capture started mid-game); board inference isn't implemented")
    start = snaps[0]
    if len(snaps) > 1:
        warnings.append(f"{len(snaps)} board snapshots (reconnect?); using the first and ignoring the others")
    snap = msgs[start]["payload"]
    gs = snap["gameState"]
    state: dict = json.loads(json.dumps(gs))  # running copy, diffs merged in

    colors = tuple(snap["playOrder"])
    seat = {c: i for i, c in enumerate(colors)}
    me_color = snap.get("playerColor")
    names_by_color = {u.get("selectedColor"): u.get("username", "") for u in snap.get("playerUserStates", [])}
    names = tuple(names_by_color.get(c) or f"color {c}" for c in colors)

    # ---- board -------------------------------------------------------------------------
    ms = gs["mapState"]
    hex_of: dict[int, int] = {}
    terrain = [DESERT] * 19
    numbers = [0] * 19
    for k, h in ms["tileHexStates"].items():
        hid = HEX_ID[(h["x"], h["y"])]
        hex_of[int(k)] = hid
        terrain[hid] = COLONIST_TERRAIN[h["type"]]
        numbers[hid] = (h.get("diceNumber") or 0) if terrain[hid] != DESERT else 0
    corner_of = {int(k): CORNER_ID[(c["x"], c["y"], c["z"])] for k, c in ms["tileCornerStates"].items()}
    edge_of = {int(k): EDGE_ID[(e["x"], e["y"], e["z"])] for k, e in ms["tileEdgeStates"].items()}
    ports = [(EDGE_ID[(p["x"], p["y"], p["z"])], COLONIST_PORT[p["type"]]) for p in ms["portEdgeStates"].values()]
    robber_tile = gs.get("mechanicRobberState", {}).get("locationTileIndex")
    board = make_board(terrain, numbers, ports, robber=hex_of.get(robber_tile))
    if any(c.get("owner") is not None for c in ms["tileCornerStates"].values()):
        warnings.append("the snapshot already has buildings on it (capture started after setup)")

    # ---- settings ----------------------------------------------------------------------
    cs = snap.get("gameSettings", {})
    settings = GameSettings(
        num_players=len(colors),
        vp_to_win=cs.get("victoryPointsToWin", 10),
        discard_limit=cs.get("cardDiscardLimit", 7),
        friendly_robber=bool(cs.get("friendlyRobber", False)),
        friendly_robber_vp=2,
        hide_bank_cards=bool(cs.get("hideBankCards", False)),
        # diceSetting 1 matches our balanced dice (no impossible rolls); 0 doesn't, so it is
        # read as random dice. replayer.dice_check tests this on every recording (WORKLOG).
        dice_mode="balanced" if cs.get("diceSetting") == 1 else "random",
        max_trade_offers_per_turn=10_000,
        expansions=frozenset({"1v1"}) if len(colors) == 2 else frozenset(),
        options={"max_trade_cards_per_side": 19},
    )

    # ---- walk the diffs ----------------------------------------------------------------
    actions: list[Action] = []
    checkpoints: list[Checkpoint] = []
    unknown: dict[int, int] = {}
    seen_logs = {int(k) for k in gs.get("gameLogState", {})}
    seen_chat = {int(k) for k in gs.get("gameChatState", {})}
    offers: dict[str, dict] = {}  # Colonist trade id -> negotiation entry
    last_seq = msgs[start].get("sequence") or 0
    winner = None
    final_vp: dict[int, dict[str, int]] = {}
    own_dev: list[int] = []
    for m in msgs[start + 1:]:
        mtype = m.get("type")
        seq = m.get("sequence") or 0
        if seq and last_seq and seq > last_seq + 1:
            warnings.append(f"sequence gap {last_seq} -> {seq}: {seq - last_seq - 1} message(s) missing")
        if seq:
            last_seq = max(last_seq, seq)
        if mtype == 45:
            players = m["payload"].get("endGameState", {}).get("players", {})
            for c, info in players.items():
                c = int(c)
                if c in seat:
                    final_vp[seat[c]] = {k: int(v) for k, v in (info.get("victoryPoints") or {}).items()}
                    if info.get("winningPlayer"):
                        winner = seat[c]
            continue
        if mtype == 4:
            continue
        if mtype != 91:
            continue
        diff = m["payload"].get("diff") or {}
        # Map changes in this diff, queued per kind: new owners of corners and edges, city upgrades.
        mdiff = diff.get("mapState") or {}
        new_corners, new_cities, new_edges = [], [], []
        for k, v in (mdiff.get("tileCornerStates") or {}).items():
            if not isinstance(v, dict):
                continue
            if v.get("buildingType") == 2:
                new_cities.append(corner_of[int(k)])
            elif v.get("owner") is not None:
                new_corners.append((v["owner"], corner_of[int(k)]))
        for k, v in (mdiff.get("tileEdgeStates") or {}).items():
            if isinstance(v, dict) and v.get("owner") is not None:
                new_edges.append((v["owner"], edge_of[int(k)]))
        robber_diff = (diff.get("mechanicRobberState") or {}).get("locationTileIndex")
        dev_diff = (((diff.get("mechanicDevelopmentCardsState") or {}).get("players") or {}).get(str(me_color)) or {})
        new_dev_cards = (dev_diff.get("developmentCards") or {}).get("cards")
        _merge(state, {k: v for k, v in diff.items() if k != "gameLogState"})

        def pop(queue, color):
            for i, (owner, where) in enumerate(queue):
                if owner == color:
                    del queue[i]
                    return where
            return None

        logs = diff.get("gameLogState") or {}
        for k in sorted(logs, key=int):
            v = logs[k]
            if not isinstance(v, dict) or "text" not in v or int(k) in seen_logs:
                continue
            seen_logs.add(int(k))
            t = v["text"]
            lt = t.get("type")
            color = t.get("playerColor")
            s = seat.get(color)
            add = lambda kind, who=s, **data: actions.append(Action(int(k), seq, kind, who, data))  # noqa: E731
            if lt == 4:  # placed a piece for free: setup, or Road Building
                if t.get("pieceEnum") == PIECE_SETTLEMENT:
                    add("setup_settlement", where=pop(new_corners, color))
                elif t.get("pieceEnum") == PIECE_ROAD:
                    add("place_road", where=pop(new_edges, color))
            elif lt == 5:  # built a piece
                piece = t.get("pieceEnum")
                if piece == PIECE_ROAD:
                    add("build", piece="road", where=pop(new_edges, color))
                elif piece == PIECE_SETTLEMENT:
                    add("build", piece="settlement", where=pop(new_corners, color))
                elif piece == PIECE_CITY:
                    add("build", piece="city", where=new_cities.pop(0) if new_cities else None)
            elif lt == 10:
                d1, d2 = t["firstDice"], t["secondDice"]
                add("roll", total=d1 + d2, pair=(d1, d2))
            elif lt == 55:
                add("discard", cards=sorted(COLONIST_RESOURCE[c] for c in t.get("cardEnums", [])))
            elif lt == 11 and t.get("pieceEnum") == PIECE_ROBBER:
                tile = robber_diff if robber_diff is not None else state.get("mechanicRobberState", {}).get(
                    "locationTileIndex")
                add("robber", hex=hex_of.get(tile))
            elif lt == 16:
                add("steal", who=seat.get(t.get("playerColorThief")), thief=seat.get(t.get("playerColorThief")),
                    victim=seat.get(t.get("playerColorVictim")), card=None)
            elif lt == 14:  # the recorder stole from playerColor
                cards = t.get("cardEnums") or [0]
                add("steal", who=seat.get(me_color), thief=seat.get(me_color), victim=s,
                    card=COLONIST_RESOURCE.get(cards[0]))
            elif lt == 15:  # playerColor stole from the recorder
                cards = t.get("cardEnums") or [0]
                add("steal", thief=s, victim=seat.get(me_color), card=COLONIST_RESOURCE.get(cards[0]))
            elif lt == 1:  # bought a development card
                card = None
                if color == me_color and new_dev_cards is not None:
                    added = list(new_dev_cards)
                    for c in own_dev:
                        if c in added:
                            added.remove(c)
                    card = COLONIST_DEV.get(added[-1]) if added else None
                add("buy_dev", card=card)
            elif lt == 20:
                add("play_dev", card=COLONIST_DEV.get(t.get("cardEnum")))
            elif lt == 21:
                add("year_of_plenty", cards=sorted(COLONIST_RESOURCE[c] for c in t.get("cardEnums", [])))
            elif lt == 86:
                add("monopoly", resource=COLONIST_RESOURCE[t["cardEnum"]], amount=t.get("amountStolen", 0))
            elif lt == 116:
                add("bank_trade", give=[COLONIST_RESOURCE[c] for c in t.get("givenCardEnums", [])],
                    get=[COLONIST_RESOURCE[c] for c in t.get("receivedCardEnums", [])])
            elif lt == 115:
                add("player_trade", partner=seat.get(t.get("acceptingPlayerColor")),
                    give=_counts(t.get("givenCardEnums", [])), get=_counts(t.get("receivedCardEnums", [])))
            elif lt == 47:
                add("gain", cards=_counts(t.get("cardsToBroadcast", [])), setup=t.get("distributionType") == 0)
            elif lt in (66, 68):
                award = "longest_road" if t.get("achievementEnum") == 0 else "largest_army"
                holder = seat.get(t.get("playerColorNew", color))
                add("award", who=holder, award=award, holder=holder)
            elif lt == 146:
                add("shortage", who=None, info={kk: vv for kk, vv in t.items() if kk != "type"})
            elif lt in (0, 2, 22, 24, 44, 45, 49, 58, 60, 64, 73, 74, 87, 113, 114, 117, 118):
                pass  # turn markers, notices, unexecuted trade offers, embargoes: no game effect
            else:
                unknown[lt] = unknown.get(lt, 0) + 1
        # Chat arrives in its own diffs. Only messages typed by players (text type 0) are kept;
        # Colonist sends HTML entities, which are decoded here (render as text, never as HTML).
        for k in sorted(diff.get("gameChatState") or {}, key=int):
            v = diff["gameChatState"][k]
            if not isinstance(v, dict) or int(k) in seen_chat:
                continue
            seen_chat.add(int(k))
            t = v.get("text") or {}
            if t.get("type") == 0 and isinstance(t.get("message"), str) and t["message"].strip():
                actions.append(Action(int(k), seq, "chat", seat.get(t.get("from")),
                                      {"text": html.unescape(t["message"])}))
        # Trade negotiation: offers and counters appear in tradeState.activeOffers with
        # each player's response (1 accepted, 2 declined, 0 not yet), and are set to null
        # when closed. Executed trades are matched from log type 115 at the end.
        for tid, o in ((diff.get("tradeState") or {}).get("activeOffers") or {}).items():
            if isinstance(o, dict) and "creator" in o and tid not in offers and seat.get(o["creator"]) is not None:
                offers[tid] = {
                    "id": tid, "sequence": seq, "after_action": len(actions),
                    "turn": (state.get("currentState") or {}).get("completedTurns"),
                    "proposer": seat[o["creator"]],
                    "give": _counts([c for c in o.get("offeredResources") or [] if c in COLONIST_RESOURCE]),
                    "get": _counts([c for c in o.get("wantedResources") or [] if c in COLONIST_RESOURCE]),
                    "counter_to": o.get("counterOfferInResponseToTradeId"),
                    "responses": {}, "response_order": [], "outcome": None, "partner": None,
                    # "?" cards: how many unspecified cards the proposer would give / wants.
                    "open_give": (o.get("offeredResources") or []).count(ANY_CARD),
                    "open_get": (o.get("wantedResources") or []).count(ANY_CARD),
                }
            if isinstance(o, dict) and tid in offers:
                for c, r in (o.get("playerResponses") or {}).items():
                    if int(c) in seat and r in (1, 2):
                        who = seat[int(c)]
                        offers[tid]["responses"][who] = "accept" if r == 1 else "reject"
                        # Responses arrive one diff at a time, so their order is who answered first.
                        if who not in [x[0] for x in offers[tid]["response_order"]]:
                            offers[tid]["response_order"].append((who, offers[tid]["responses"][who], seq))
        if new_dev_cards is not None:
            own_dev = list(new_dev_cards)

        hands = {}
        own = None
        for c, ps in (state.get("playerStates") or {}).items():
            c = int(c)
            if c in seat and isinstance(ps, dict):
                cards = (ps.get("resourceCards") or {}).get("cards") or []
                hands[seat[c]] = len(cards)
                if c == me_color and all(x in COLONIST_RESOURCE for x in cards):
                    own = _counts(cards)
        checkpoints.append(Checkpoint(len(actions), seq, hands, own))

    if winner is None:
        warnings.append("no game result (recording stopped before the end)")
    final_vp_cards = {s: v.get("2", 0) for s, v in final_vp.items()}
    negotiations = _settle_negotiations(list(offers.values()), actions)
    return GameRecord(
        path=path,
        extension_version=recording.get("extensionVersion"),
        settings=settings,
        board=board,
        colors=colors,
        names=names,
        me=seat.get(me_color),
        actions=actions,
        checkpoints=checkpoints,
        winner=winner,
        final_vp=final_vp,
        final_vp_cards=final_vp_cards,
        colonist_settings=dict(cs),
        warnings=warnings,
        unknown_log_types=unknown,
        negotiations=negotiations,
    )


def _settle_negotiations(entries: list[dict], actions: list[Action]) -> list[dict]:
    """Mark each offer traded / countered / no_takers, matching executed trades (log 115)
    to the latest open offer with the same terms. Entries use the same shape as
    games.catan.trades.negotiations(): `give` is what the proposer hands over."""
    for a in actions:
        if a.kind != "player_trade":
            continue
        give, get, partner = tuple(a.data["give"]), tuple(a.data["get"]), a.data["partner"]
        match = None
        for e in reversed(entries):
            if e["outcome"] is not None or e["after_action"] > actions.index(a):
                continue
            if e["proposer"] == a.seat and e["give"] == give and e["get"] == get:
                match, who = e, partner
            elif e["proposer"] == partner and e["give"] == get and e["get"] == give:
                match, who = e, a.seat
            if match:
                break
        if match:
            match["outcome"], match["partner"] = "traded", who
            match["responses"][who] = "accept"  # executing the trade is the acceptance
    by_id = {e["id"]: e for e in entries}
    for e in entries:
        parent = by_id.get(e["counter_to"])
        if e["outcome"] == "traded" and parent is not None and parent["outcome"] is None:
            parent["outcome"] = "countered"
    for e in entries:
        e["responses"].pop(e["proposer"], None)  # Colonist marks a counter's author as accepting it
        e["open_request"] = bool(e["open_give"] or e["open_get"])
        if e["outcome"] is None:
            e["outcome"] = "not_taken" if e["counter_to"] else "no_takers"
    return entries
