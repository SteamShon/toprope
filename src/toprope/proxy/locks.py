"""The gate's locks (ADR-0074 stage 2b), shared by every proxy on one store: files beside it, which the
system frees when a process dies. Always taken in this order, and never waited for while holding an
object's:

1. **calls**: held for a whole call. One at a time, or shared when the binding says `parallel: true`.
   Who waits for it holds the turn, so that shared ones who come later do not keep it from who goes alone.
2. **one per object**: held until the object's call ends, so that a call still going is told from one
   whose process stopped.
3. **the store**: held to decide and to record, and let go while the upstream works.
"""
from __future__ import annotations

import hashlib
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..errors import fixed

SLOTS = 1024             # objects share this many files: two on one file only wait for each other


class StillRunning(Exception):
    """Another call held a lock for longer than this one waits."""


def _take(path: Path, how: int) -> Any | None:
    import fcntl
    f = open(path, "a")
    try:
        fcntl.flock(f, how)
    except BlockingIOError:
        f.close()
        return None
    except BaseException:
        f.close()
        raise
    return f


def _free(f: Any) -> None:
    import fcntl
    try:
        fcntl.flock(f, fcntl.LOCK_UN)         # said, not left to the close: a child started just now may share the file
    finally:
        f.close()


class Gate:
    """One call's hold on the store and on the objects it calls the upstream for."""

    def __init__(self, store: Path, slots: Path):
        self._path, self._slots = store, slots
        self._store: Any = None
        self._objects: dict[str, Any] = {}

    def __enter__(self) -> Gate:
        import fcntl
        self._store = _take(self._path, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc: object) -> None:
        self.let_go()
        f, self._store = self._store, None
        if f is not None:
            _free(f)

    @contextmanager
    def away(self) -> Iterator[None]:
        """The store is let go meanwhile: others decide and record. What was read of it before is old after."""
        f, self._store = self._store, None
        _free(f)
        try:
            yield
        finally:
            self.__enter__()

    def hold(self, oid: str, wait: float = 0) -> bool:
        """Hold an object until `let_go`. It waits only while holding no other, so two calls that
        want each other's object cannot stop each other for good."""
        import fcntl
        slot = self._slot(oid)
        if slot in self._objects:
            return True
        until = time.monotonic() + (0 if self._objects else wait)
        while (f := _take(self._slots / slot, fcntl.LOCK_EX | fcntl.LOCK_NB)) is None:
            if time.monotonic() >= until:
                return False
            with self.away():
                time.sleep(0.05)
        self._objects[slot] = f
        return True

    def holds(self, oid: str) -> bool:
        return self._slot(oid) in self._objects

    def let_go(self, oid: str | None = None) -> None:
        """One object, or all of them."""
        for slot in list(self._objects) if oid is None else [self._slot(oid)]:
            _free(self._objects.pop(slot))

    @staticmethod
    def _slot(oid: str) -> str:
        return f"{int(hashlib.sha256(oid.encode()).hexdigest(), 16) % SLOTS:04d}"


class StoreLock:
    """The locks of one store: a SQLite file or a JSONL folder."""

    wait = 30.0                               # seconds a call waits for others, before it says that they still run

    def __init__(self, store: str):
        kind, _, where = store.partition(":")
        if kind not in ("sqlite", "jsonl") or not where.strip() or where.startswith((":memory:", "file:")):
            raise SystemExit(fixed(f"toprope-proxy cannot share its gate over the store {store!r}",
                                   "use `--store sqlite:FILE` (or `jsonl:DIR`) with a real path; a memory store forgets "
                                   "what was done, and several proxies on one database need a shared lock M0b brings",
                                   gap="proxy-shared-store-lock"))
        try:
            import fcntl  # noqa: F401  (POSIX file locks; checked at start, not at the first call)
        except ImportError:
            raise SystemExit(fixed("toprope-proxy needs POSIX file locks, which this system lacks",
                                   "run the proxy on Linux or macOS")) from None
        real = Path(where).resolve()                    # a symlinked store shares its target's lock
        base = f"{real.name}.proxy" if kind == "sqlite" else ".proxy"
        folder = real.parent if kind == "sqlite" else real
        self.path = folder / f"{base}.lock"             # the calls': the one lock of versions before v0.5.0
        self._store, self._slots = folder / f"{base}.store.lock", folder / f"{base}.objects"
        self._turn = folder / f"{base}.turn.lock"
        self._slots.mkdir(parents=True, exist_ok=True)

    def gate(self) -> Gate:
        """For a step that calls nothing upstream, such as a person's decision."""
        return Gate(self._store, self._slots)

    @contextmanager
    def calls(self, shared: bool = False) -> Iterator[Gate]:
        """For steps that call the upstream: one at a time, or beside the others that are `shared`."""
        import fcntl
        until = time.monotonic() + self.wait

        def take(path: Path, how: int) -> Any:
            while (f := _take(path, how | fcntl.LOCK_NB)) is None:
                if time.monotonic() >= until:
                    raise StillRunning(fixed("another call through the proxy is still running",
                                             "try again in a moment; a call asked again with the same key is not sent twice"))
                time.sleep(0.05)
            return f
        turn = take(self._turn, fcntl.LOCK_EX)
        try:
            f = take(self.path, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        finally:
            _free(turn)
        try:
            with self.gate() as g:
                yield g
        finally:
            _free(f)


__all__ = ["Gate", "StillRunning", "StoreLock"]
