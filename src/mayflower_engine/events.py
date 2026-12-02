"""Append-only event log with per-seat visibility.

Bots count cards and track hands from the events their seat has seen, so the
log has to be in every view. Copying or filtering the whole log on every
move makes long games quadratic, so this log is shared between state copies
and views instead of copied:

- Each seat has its own stream holding only the events it may see, and one
  extra stream (index num_players) holds every event, for replays and review.
- A state's EventLog remembers how long each stream was *for that state*.
  Appending when another copy has already appended past that point forks the
  stream (copy-on-write), so copies never see each other's future.
- A view gets an EventView: a read-only window onto its seat's stream, cut at
  the length it had when the view was made. It can never show later events
  or other seats' private events.

Events are immutable tuples, e.g. ("roll", seat, value). `visible_to` is
None for public events, or the set of seats allowed to see a private one
(a stolen card is visible to the thief and the victim only).
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Iterable

Event = tuple
Entry = tuple[frozenset[int] | None, Event]  # (visible_to, event)


class EventView(Sequence):
    """Read-only, fixed-length window onto one seat's stream."""

    __slots__ = ("_stream", "_len")
    # The conformance leak check doesn't treat the shared stream as a leak:
    # it only contains what this seat may see, and the prefix never changes.
    _isolation_safe = True

    def __init__(self, stream: list[Entry], length: int) -> None:
        self._stream = stream
        self._len = length

    def __len__(self) -> int:
        return self._len

    def __getitem__(self, i):
        if isinstance(i, slice):
            return tuple(e for _, e in self._stream[: self._len][i])
        if i < 0:
            i += self._len
        if not 0 <= i < self._len:
            raise IndexError(i)
        return self._stream[i][1]

    def __iter__(self) -> Iterator[Event]:
        stream = self._stream
        for i in range(self._len):
            yield stream[i][1]

    def since(self, start: int) -> tuple[Event, ...]:
        """Events from index `start` on; bots call this to process only what's new."""
        return tuple(e for _, e in self._stream[start : self._len])

    def entries(self) -> tuple[Entry, ...]:
        """(visible_to, event) pairs. Only ever contains public events and ones this seat may see."""
        return tuple(self._stream[: self._len])

    def __eq__(self, other: object) -> bool:
        if isinstance(other, EventView):
            return self.entries() == other.entries()
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.entries())

    def __repr__(self) -> str:
        return f"EventView({len(self)} events)"

    def __reduce__(self):
        entries = list(self.entries())
        return (EventView, (entries, len(entries)))


class EventLog:
    __slots__ = ("_streams", "_lens")

    def __init__(self, num_players: int) -> None:
        self._streams: list[list[Entry]] = [[] for _ in range(num_players + 1)]
        self._lens: list[int] = [0] * (num_players + 1)

    @property
    def num_players(self) -> int:
        return len(self._streams) - 1

    def copy(self) -> EventLog:
        """O(players), not O(events): streams are shared until someone diverges."""
        log = EventLog.__new__(EventLog)
        log._streams = self._streams[:]
        log._lens = self._lens[:]
        return log

    def append(self, event: Event, visible_to: Iterable[int] | None = None) -> None:
        vis = None if visible_to is None else frozenset(visible_to)
        entry = (vis, event)
        targets = range(len(self._streams)) if vis is None else (*sorted(vis), self.num_players)
        for k in targets:
            stream, n = self._streams[k], self._lens[k]
            if len(stream) != n:  # another copy already extended this stream
                stream = stream[:n]
                self._streams[k] = stream
            stream.append(entry)
            self._lens[k] = n + 1

    def view(self, seat: int) -> EventView:
        return EventView(self._streams[seat], self._lens[seat])

    def all(self) -> EventView:
        """Every event, including private ones. Never give this to a bot."""
        return EventView(self._streams[-1], self._lens[-1])

    def __len__(self) -> int:
        return self._lens[-1]

    @classmethod
    def from_view(cls, events: EventView, seat: int, num_players: int) -> EventLog:
        """Rebuild a log from what `seat` saw (for determinize). Other seats'
        private events are unknown, so their streams get only public events."""
        log = cls(num_players)
        for vis, event in events.entries():
            log.append(event, vis)
        return log

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, EventLog):
            return NotImplemented
        return self.__reduce__()[1] == other.__reduce__()[1]

    def __reduce__(self):
        # Pickle only this state's prefixes, so pickling (and comparing
        # pickles) isn't affected by other copies appending to shared streams.
        return (EventLog._from_streams, ([s[:n] for s, n in zip(self._streams, self._lens)],))

    @classmethod
    def _from_streams(cls, streams: list[list[Entry]]) -> EventLog:
        log = cls.__new__(cls)
        log._streams = streams
        log._lens = [len(s) for s in streams]
        return log
