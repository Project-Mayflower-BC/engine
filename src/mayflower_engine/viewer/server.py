"""Localhost server for the game viewer (standard library only).

    uv run python -m mayflower_engine.viewer [--recordings ~/Downloads] [--port 8765]

Routes:
    /                         the viewer page
    /api/recordings           Collector recordings in the recordings folder
    /api/recording?name=F     frames for recording F, replayed through the rules
    /api/simulate?seed=&players=&trades=&max_turns=   frames for a new random-bot game

It binds to 127.0.0.1 only: recordings contain private data (usernames, a
reconnect token), so they are never served beyond this machine.
"""

from __future__ import annotations

import json
import threading
import traceback
import webbrowser
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ..bots import RandomBot
from ..games.catan import CatanGame
from ..replay.colonist import LoadError, load
from ..replay.replayer import replay
from ..runner import play_game
from ..settings import GameSettings
from . import frames

STATIC = Path(__file__).with_name("static")


def list_recordings(folder: Path) -> list[dict]:
    out = []
    for p in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            with p.open("r", encoding="utf-8") as f:
                head = f.read(200)
        except OSError:
            continue
        if "colonist-session-collector" in head:
            st = p.stat()
            out.append({"name": p.name, "size": st.st_size, "modified": st.st_mtime})
    return out


@lru_cache(maxsize=16)
def recording_frames(path: str, mtime: float) -> dict:
    record = load(path)
    return frames.from_replay(replay(record))


def simulate(seed: int, players: int, trades: bool, max_turns: int | None) -> dict:
    settings = GameSettings(num_players=players, max_trade_offers_per_turn=3 if trades else 0, max_turns=max_turns)
    game = CatanGame()
    result = play_game(game, [RandomBot() for _ in range(players)], settings, seed)
    return frames.from_moves(settings, seed, result.moves, title=f"Random bots, seed {seed}")


def make_handler(folder: Path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # keep the console quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, code: int = 200) -> None:
            self._send(code, json.dumps(data, separators=(",", ":")).encode(), "application/json")

        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            try:
                if url.path in ("/", "/index.html"):
                    self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
                elif url.path == "/api/recordings":
                    self._json({"folder": str(folder), "recordings": list_recordings(folder)})
                elif url.path == "/api/recording":
                    name = Path(q.get("name", "")).name  # no paths outside the folder
                    path = folder / name
                    if not name or not path.is_file():
                        self._json({"error": f"no recording {name!r}"}, 404)
                        return
                    self._json(recording_frames(str(path), path.stat().st_mtime))
                elif url.path == "/api/simulate":
                    seed = int(q.get("seed", "0"))
                    players = max(2, min(4, int(q.get("players", "4"))))
                    trades = q.get("trades", "0") == "1"
                    max_turns = int(q["max_turns"]) if q.get("max_turns") else None
                    self._json(simulate(seed, players, trades, max_turns))
                else:
                    self._json({"error": "not found"}, 404)
            except ConnectionError:
                # The browser went away mid-response (reload, closed tab); nothing to send to.
                self.close_connection = True
            except LoadError as e:
                self._json({"error": str(e)}, 422)
            except Exception as e:  # report to the page instead of dropping the connection
                traceback.print_exc()
                try:
                    self._json({"error": f"{type(e).__name__}: {e}"}, 500)
                except ConnectionError:
                    self.close_connection = True

    return Handler


def serve(folder: Path, port: int = 8765, open_browser: bool = True) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(folder))
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Mayflower viewer on {url}  (recordings: {folder})  Ctrl+C to stop")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
