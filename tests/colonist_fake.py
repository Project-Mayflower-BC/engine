"""Write an engine game as a Colonist Collector recording (for tests only).

Real recordings are private (usernames, reconnect tokens) and stay out of the
repository, so loader and replay tests use recordings made from engine games
in the same wire format: a type-4 snapshot, one type-91 diff per move with the
game-log entries, map changes and hand counts Colonist would send, and a
type-45 result. Colonist colour 1 is the first player, so the loader's seat j is engine seat
(first_player + j) % n; `make_recording` returns that map.
"""

from __future__ import annotations

from mayflower_engine.games.catan import CatanGame
from mayflower_engine.games.catan import state as S
from mayflower_engine.games.catan.constants import VICTORY_POINT
from mayflower_engine.games.catan.topology import CORNER_COORDS, EDGE_COORDS, HEX_COORDS
from mayflower_engine.replay.colonist import COLONIST_DEV, COLONIST_PORT, COLONIST_RESOURCE, COLONIST_TERRAIN

RES = {v: k for k, v in COLONIST_RESOURCE.items()}  # ours -> Colonist
TERRAIN = {v: k for k, v in COLONIST_TERRAIN.items()}
PORT = {v: k for k, v in COLONIST_PORT.items() if k != 1}
PORT[5] = 1
DEV = {v: k for k, v in COLONIST_DEV.items()}
PIECE = {"road": 0, "settlement": 2, "city": 3}
GAME = CatanGame()


def _cards(counts):
    return [RES[r] for r in range(5) for _ in range(counts[r])]


def make_recording(settings, seed, moves, me: int = 0, chats: dict | None = None) -> dict:
    """`chats`: {move index: (seat, text)}, sent as a chat diff after that move."""
    n = settings.num_players
    s = GAME.new_game(settings, seed)
    b = s.board
    # Colonist's playOrder starts with the first player: colour 1 places first.
    color = [((p - s.first_player) % n) + 1 for p in range(n)]
    play_order = list(range(1, n + 1))
    gs = {
        "mapState": {
            "tileHexStates": {str(h): {"x": x, "y": y, "type": TERRAIN[b.hex_terrain[h]],
                                       "diceNumber": b.hex_number[h]} for h, (x, y) in enumerate(HEX_COORDS)},
            "tileCornerStates": {str(c): {"x": x, "y": y, "z": z} for c, (x, y, z) in enumerate(CORNER_COORDS)},
            "tileEdgeStates": {str(e): {"x": x, "y": y, "z": z} for e, (x, y, z) in enumerate(EDGE_COORDS)},
            "portEdgeStates": {str(i): {"x": EDGE_COORDS[e][0], "y": EDGE_COORDS[e][1], "z": EDGE_COORDS[e][2],
                                        "type": PORT[k]} for i, (e, k) in enumerate(b.ports)},
        },
        "mechanicRobberState": {"locationTileIndex": b.desert},
        "playerStates": {str(color[p]): {"resourceCards": {"cards": []}} for p in range(n)},
        "gameLogState": {"0": {"text": {"type": 2}}},
        "mechanicDevelopmentCardsState": {"players": {str(color[me]): {"developmentCards": {"cards": []}}}},
    }
    msgs = [
        {"type": 6, "payload": False, "sequence": 1},
        {"type": 4, "sequence": 2, "payload": {
            "playerColor": color[me], "playOrder": play_order, "gameState": gs,
            "playerUserStates": [{"username": f"P{p}", "selectedColor": color[p]} for p in range(n)],
            "gameSettings": {"victoryPointsToWin": settings.vp_to_win, "cardDiscardLimit": settings.discard_limit,
                             "friendlyRobber": settings.friendly_robber, "hideBankCards": settings.hide_bank_cards,
                             "diceSetting": 1 if settings.dice_mode == "balanced" else 0},
        }},
    ]
    log_i = 1
    discarded = {p: [] for p in range(n)}
    yop: list[int] = []
    chat_i = 0
    for move_i, (seat, move) in enumerate(moves):
        before = len(s.events)
        s = GAME.apply(s, move)
        new = list(s.events.all()[before:])
        logs, corners, edges, extra = [], {}, {}, {}
        for e in new:
            k = e[0]
            if k == "build":
                _, p, piece, where, paid = e
                if piece == "road":
                    edges[str(where)] = {"owner": color[p], "type": 1}
                else:
                    corners[str(where)] = {"owner": color[p], "buildingType": 2 if piece == "city" else 1}
                logs.append({"type": 5 if paid else 4, "playerColor": color[p], "pieceEnum": PIECE[piece]})
            elif k == "gain":
                logs.append({"type": 47, "playerColor": color[e[1]], "cardsToBroadcast": _cards(e[2]),
                             "distributionType": 0 if e[3] == "setup" else 1})
            elif k == "roll":
                logs.append({"type": 10, "playerColor": color[e[1]], "firstDice": e[3][0], "secondDice": e[3][1]})
            elif k == "discard":
                discarded[e[1]].append(e[2])
                if s.discard_left[e[1]] == 0 or s.phase != S.DISCARD:
                    logs.append({"type": 55, "playerColor": color[e[1]], "cardEnums": [RES[r] for r in discarded[e[1]]]})
                    discarded[e[1]] = []
            elif k == "robber":
                extra["mechanicRobberState"] = {"locationTileIndex": e[2]}
                logs.append({"type": 11, "playerColor": color[e[1]], "pieceEnum": 5})
                if e[3] is not None and me not in (e[1], e[3]):
                    logs.append({"type": 16, "playerColorThief": color[e[1]], "playerColorVictim": color[e[3]]})
            elif k == "stolen":
                _, thief, victim, r = e
                if me not in (thief, victim):
                    continue  # Colonist only shows the card to the two players involved
                if thief == me:
                    logs.append({"type": 14, "playerColor": color[victim], "cardEnums": [RES[r]]})
                else:
                    logs.append({"type": 15, "playerColor": color[thief], "cardEnums": [RES[r]]})
            elif k == "buy_dev":
                logs.append({"type": 1, "playerColor": color[e[1]]})
            elif k == "play_dev":
                logs.append({"type": 20, "playerColor": color[e[1]], "cardEnum": DEV[e[2]]})
            elif k == "take":
                yop.append(e[2])
                if s.phase != S.YEAR_OF_PLENTY:
                    logs.append({"type": 21, "playerColor": color[e[1]], "cardEnums": [RES[r] for r in yop]})
                    yop = []
            elif k == "monopoly":
                logs.append({"type": 86, "playerColor": color[e[1]], "amountStolen": sum(e[3]), "cardEnum": RES[e[2]]})
            elif k == "maritime":
                _, p, give, rate, get = e
                logs.append({"type": 116, "playerColor": color[p], "givenCardEnums": [RES[give]] * rate,
                             "receivedCardEnums": [RES[get]]})
            elif k == "trade":
                _, a, bb, give, get = e
                logs.append({"type": 115, "playerColor": color[a], "acceptingPlayerColor": color[bb],
                             "givenCardEnums": _cards(give), "receivedCardEnums": _cards(get)})
            elif k == "turn":
                logs.append({"type": 44})
        diff = {"playerStates": {str(color[p]): {"resourceCards": {"cards": _cards(s.hands[p]) if p == me
                                                                   else [0] * sum(s.hands[p])}} for p in range(n)},
                **extra}
        if corners or edges:
            diff["mapState"] = {"tileCornerStates": corners, "tileEdgeStates": edges}
        diff["mechanicDevelopmentCardsState"] = {"players": {str(color[me]): {"developmentCards": {
            "cards": [DEV[c] for c in range(5) for _ in range(s.dev_hands[me][c])]}}}}
        if logs:
            diff["gameLogState"] = {}
            for entry in logs:
                diff["gameLogState"][str(log_i)] = {"text": entry}
                log_i += 1
        msgs.append({"type": 91, "sequence": len(msgs) + 1, "payload": {"diff": diff}})
        if chats and move_i in chats:
            who, text = chats[move_i]
            msgs.append({"type": 91, "sequence": len(msgs) + 1, "payload": {"diff": {"gameChatState": {
                str(chat_i): {"text": {"type": 0, "message": text, "from": color[who]}}}}}})
            chat_i += 1
    players = {}
    for p in range(n):
        on_board = [s.corner_level[c] for c in range(54) if s.corner_owner[c] == p]
        players[str(color[p])] = {"victoryPoints": {
            "0": on_board.count(1), "1": on_board.count(2), "2": s.dev_hands[p][VICTORY_POINT],
            "3": int(s.longest_road == p), "4": int(s.largest_army == p)}, "winningPlayer": s.winner == p}
    msgs.append({"type": 45, "sequence": len(msgs) + 1, "payload": {"endGameState": {"players": players}}})
    return {
        "schema": "colonist-session-collector/v1",
        "extensionVersion": "test",
        "events": [{"kind": "message", "decoded": {"id": "130", "data": m}} for m in msgs],
    }, s, [color[p] - 1 for p in range(n)]
