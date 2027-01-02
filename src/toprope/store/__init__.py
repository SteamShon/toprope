"""The EventStore port and the in-memory adapter (ADR-0012, docs/semantics.md §3, §5)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import replace
from typing import Any, Literal

from ..types import Event, Outcome
from .codec import event_from_json, event_to_json, outcome_from_json, outcome_to_json
from ..errors import fixed


class ConcurrencyError(Exception):
    """The stream moved since it was loaded (optimistic concurrency)."""


class EventStore(ABC):
    @abstractmethod
    def version(self, stream: str) -> int: ...

    @abstractmethod
    def append(self, stream: str, expected_version: int, events: list[Event]) -> list[Event]:
        """Append atomically if the stream is at `expected_version`; return events with versions."""

    @abstractmethod
    def read(self, stream: str) -> list[Event]: ...

    @abstractmethod
    def append_attempt(self, event: Event) -> None:
        """Attempts never bump a stream version (docs/semantics.md §2)."""

    @abstractmethod
    def read_attempts(self, stream: str) -> list[Event]: ...

    @abstractmethod
    def streams(self) -> list[str]: ...

    def streams_of(self, aggregate: str) -> list[str]:
        """The streams of one object type, in the order they began (ADR-0062 §2). A store with an
        index answers without reading every stream; this default reads each one's first event."""
        out = []
        for s in self.streams():
            evs = self.read(s)
            if evs and evs[0].aggregate == aggregate:
                out.append(s)
        return out

    @abstractmethod
    def claim(self, key: tuple[Any, ...]) -> Outcome | Literal["pending"] | None:
        """Atomically claim an idempotency key. Returns the stored outcome if the command already
        finished, "pending" if another call holds the claim, or None if this call now holds it."""

    @abstractmethod
    def kept(self, key: tuple[Any, ...]) -> Outcome | Literal["pending"] | None:
        """What `claim` would return, without claiming: a process that stops after asking leaves
        no key stuck."""

    def claimed(self, key: tuple[Any, ...]) -> bool:
        """Whether the key is claimed or finished."""
        return self.kept(key) is not None

    @abstractmethod
    def remember(self, key: tuple[Any, ...], outcome: Outcome) -> None:
        """Store the final outcome for a claimed key."""

    @abstractmethod
    def release(self, key: tuple[Any, ...]) -> None:
        """Drop a claim without an outcome (a transient failure), so the key can be retried."""


class MemoryEventStore(EventStore):
    """In-memory store. Events and outcomes go through the same JSON codec as the durable
    stores, so every adapter normalizes values identically (replay parity, ADR-0012)."""

    def __init__(self) -> None:
        self._streams: dict[str, list[str]] = {}
        self._attempts: dict[str, list[str]] = {}
        self._idem: dict[tuple[Any, ...], str] = {}   # "pending" or an encoded outcome
        self._types: dict[str, str] = {}              # stream -> its object type, as it began

    def version(self, stream: str) -> int:
        return len(self._streams.get(stream, []))

    def append(self, stream: str, expected_version: int, events: list[Event]) -> list[Event]:
        if self.version(stream) != expected_version:
            raise ConcurrencyError(f"{stream}: expected v{expected_version}, at v{self.version(stream)}")
        out = [replace(e, version=expected_version + i + 1) for i, e in enumerate(events)]
        encoded = [event_to_json(e) for e in out]          # encode all first: all-or-nothing
        self._streams.setdefault(stream, []).extend(encoded)
        if expected_version == 0 and out:
            self._types[stream] = out[0].aggregate
        return [event_from_json(t) for t in encoded]

    def read(self, stream: str) -> list[Event]:
        return [event_from_json(t) for t in self._streams.get(stream, [])]

    def append_attempt(self, event: Event) -> None:
        self._attempts.setdefault(event.stream, []).append(event_to_json(event))

    def read_attempts(self, stream: str) -> list[Event]:
        return [event_from_json(t) for t in self._attempts.get(stream, [])]

    def streams(self) -> list[str]:
        return list(self._streams)

    def streams_of(self, aggregate: str) -> list[str]:
        return [s for s, t in self._types.items() if t == aggregate]

    def claim(self, key):
        if (v := self.kept(key)) is None:
            self._idem[key] = "pending"
        return v

    def kept(self, key):
        v = self._idem.get(key)
        return v if v is None or v == "pending" else outcome_from_json(v)

    def remember(self, key, outcome: Outcome) -> None:
        self._idem[key] = outcome_to_json(outcome)

    def release(self, key) -> None:
        if self._idem.get(key) == "pending":   # never forget a finished outcome
            del self._idem[key]


def open_store(spec: str) -> EventStore:
    """`memory`, `sqlite:PATH`, `postgres:DSN` or `jsonl:DIR` (append-only lines, for git)."""
    if spec == "memory":
        return MemoryEventStore()
    kind, _, arg = spec.partition(":")
    if kind == "sqlite":
        from .sqlite import SQLiteEventStore
        return SQLiteEventStore(arg)
    if kind == "jsonl":
        from .jsonl import JSONLEventStore
        return JSONLEventStore(arg)
    if kind == "postgres":
        from .postgres import PostgresEventStore
        return PostgresEventStore(arg)
    raise ValueError(fixed(f"unknown store {spec!r}: use memory, sqlite:PATH, postgres:DSN or jsonl:DIR",
                           "give --store as memory, sqlite:PATH, postgres:DSN or jsonl:DIR"))
