"""Loading Colonist recordings and replaying them through the rules (FR-03)."""

import os
from pathlib import Path

import pytest

from mayflower_engine import GameSettings, RandomBot, play_game
from mayflower_engine.games.catan import CatanGame
from mayflower_engine.replay import LoadError, load, replay
from mayflower_engine.replay.colonist import parse
from mayflower_engine.viewer import frames

from colonist_fake import make_recording

GAME = CatanGame()


def _engine_game(seed, **settings):
    s = GameSettings(**settings)
    return s, play_game(GAME, [RandomBot() for _ in range(s.num_players)], s, seed).moves


@pytest.mark.parametrize(
    "seed,settings",
    [
        (1, {}),
        (2, {"max_trade_offers_per_turn": 0}),
        (3, {"num_players": 3}),
        (4, {"dice_mode": "balanced", "hide_bank_cards": True}),
        (5, {"friendly_robber": True}),
    ],
)
def test_a_recorded_engine_game_replays_exactly(seed, settings):
    gs, moves = _engine_game(seed, **settings)
    recording, truth, to_replay = make_recording(gs, seed, moves)
    record = parse(recording)
    assert record.board == truth.board
    result = replay(record)
    assert not result.errors, result.errors[:3]
    assert not result.mismatches, result.mismatches[:3]
    final = result.final
    m = lambda seat: -1 if seat == -1 else to_replay[seat]  # noqa: E731
    assert final.winner == m(truth.winner)
    assert final.corner_owner == [m(o) for o in truth.corner_owner] and final.corner_level == truth.corner_level
    assert final.edge_owner == [m(o) for o in truth.edge_owner]
    for seat in range(gs.num_players):
        assert sum(final.hands[m(seat)]) == sum(truth.hands[seat])
    assert final.hands[m(0)] == truth.hands[0]  # the recorder's hand is exact


def test_chat_replays_with_speaker_and_turn():
    gs, moves = _engine_game(8, max_turns=30)
    chats = {40: (1, "anyone have wheat?"), 41: (2, "1 ore for 1 wheat &amp; no more")}
    recording, truth, to_replay = make_recording(gs, 8, moves, chats=chats)
    result = replay(parse(recording))
    assert not result.errors and not result.mismatches
    said = [e for e in result.final.events.all() if e[0] == "chat"]
    assert [(e[1], e[4]) for e in said] == [(to_replay[1], "anyone have wheat?"), (to_replay[2], "1 ore for 1 wheat & no more")]
    state_at_40 = GAME.new_game(gs, 8)
    for _, m in moves[:41]:
        state_at_40 = GAME.apply(state_at_40, m)
    assert said[0][2] == state_at_40.turn  # the turn it was said on
    data = frames.from_replay(result)
    assert any(ev["kind"] == "chat" for f in data["frames"] for ev in f["events"])


def test_frames_for_a_replay_hide_opponents_hands():
    gs, moves = _engine_game(6)
    recording, _, to_replay = make_recording(gs, 6, moves)
    data = frames.from_replay(replay(parse(recording)))
    last = data["frames"][-1]
    me = to_replay[0]
    assert last["players"][me]["hand"] is not None
    assert all(p["hand"] is None and p["range"] is not None for k, p in enumerate(last["players"]) if k != me)
    assert len(data["frames"]) == 1 + len(replay(parse(recording)).steps)


def test_frames_for_a_simulation_show_everything():
    gs, moves = _engine_game(7, max_turns=15)
    data = frames.from_moves(gs, 7, moves)
    assert len(data["frames"]) == len(moves) + 1
    assert all(p["hand"] is not None for p in data["frames"][-1]["players"])


def test_loader_rejects_files_without_a_game(tmp_path):
    p = tmp_path / "x.json"
    p.write_text('{"schema": "colonist-session-collector/v1", "events": []}')
    with pytest.raises(LoadError):
        load(p)
    p.write_text('{"schema": "something-else"}')
    with pytest.raises(LoadError):
        load(p)
    p.write_text("[1, 2]")
    with pytest.raises(LoadError):
        load(p)


RECORDINGS = os.environ.get("MAYFLOWER_RECORDINGS")


@pytest.mark.skipif(not RECORDINGS, reason="set MAYFLOWER_RECORDINGS to a folder of Collector exports")
def test_real_recordings_replay_without_disagreements():
    checked = 0
    for path in sorted(Path(RECORDINGS).glob("*.json")):
        try:
            record = load(path)
        except LoadError:
            continue
        if any("sequence gap" in w for w in record.warnings):
            continue  # an incomplete capture can't replay; the loader reports it
        result = replay(record)
        assert not result.errors and not result.mismatches, f"{path.name}:\n{result.summary()}"
        checked += 1
    assert checked, "no complete recordings found"
