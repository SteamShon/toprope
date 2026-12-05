"""Gap signals: what the framework lacks, written where it runs (ADR-0063 §1).

Where Toprope already refuses a construct it has not built, leaves an element out of a model, or
raises an error it marks as its own gap, it writes a line to a local log. Nothing is sent
anywhere. A person reads the log with `toprope gaps`, and may send a coordinate upstream
(ADR-0063 §4).

    {"kind": "not-built", "coord": "schema:actions.actor.external", "version": "0.0.0",
     "at": "2026-11-30T10:00:00+00:00", "where": "billing.domain.yaml"}

- **Where the log is.** `TOPROPE_GAPS` names the file, or `off` turns signals off. Without it, the
  log is `.toprope/gaps.jsonl` in the nearest directory, from the working directory up, that has
  a `.toprope/` folder: the repository that uses Toprope. A directory with none records nothing.
- **How often.** A process writes each signal (kind, coordinate, where) once, however many times
  it is hit. The count `toprope gaps` reports is the number of runs that hit it.
- **The coordinate** names the framework's part, never the user's: a schema path, the exporter's
  reason code, a catalog id. `where` is the local pointer (a file, an element); it is never
  exported.
- **A missing source** (ADR-0072 §3) is the exception: a question the base could not answer, because
  no source holds the fact. Its coordinate is the company's own fact, with the kind of source that
  would hold it (`source_kind`) and the question's words. It is the company's record: it is
  counted locally and never exported.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

KINDS = ("not-built", "left-out", "gap-error", "around-gate", "extends-domain", "local-patch", "missing-source")
SOURCE_KINDS = ("code", "lineage", "chat", "platform-api", "document", "person", "unknown")   # unknown: not known yet
ENV = "TOPROPE_GAPS"
LOG = Path(".toprope") / "gaps.jsonl"

_seen: set[tuple[str, ...]] = set()
_lock = threading.Lock()


def version() -> str:
    """The framework's version, as installed."""
    try:
        from importlib.metadata import version as v
        return v("toprope")
    except Exception:                                    # noqa: BLE001 - run from a checkout
        return "0.0.0"


def log_path(start: Path | None = None) -> Path | None:
    """The log signals go to, or None when they go nowhere."""
    env = os.environ.get(ENV)
    if env is not None:
        return None if env.strip().lower() in ("", "off", "0", "no") else Path(env)
    here = (start or Path.cwd()).resolve()
    for d in (here, *here.parents):
        if (d / ".toprope").is_dir():
            return d / LOG
    return None


@dataclass(frozen=True)
class Signal:
    kind: str
    coord: str
    version: str
    at: str
    where: str = ""
    extra: tuple[tuple[str, str], ...] = ()     # a missing source's `source_kind` and `question`

    def line(self) -> str:
        return json.dumps({"kind": self.kind, "coord": self.coord, "version": self.version,
                           "at": self.at, "where": self.where, **dict(self.extra)}, sort_keys=True)


def record(kind: str, coord: str, where: str = "", *, once: bool = False,
           extra: dict[str, str] | None = None) -> Signal | None:
    """Write one gap signal, once per process. Never raises: a signal that cannot be written is
    dropped, and the work that hit the gap goes on as it would have. With `once`, a signal the log
    already holds (same kind, coordinate and place) is not written again: for a fact about the
    declaration, not an event of a run."""
    if kind not in KINDS:
        from ..errors import fixed
        raise ValueError(fixed(f"unknown gap kind {kind!r}", f"use one of {', '.join(KINDS)}"))
    more = tuple(sorted((extra or {}).items()))
    key = (kind, coord, where, *(f"{k}={v}" for k, v in more))
    with _lock:
        if key in _seen:
            return None
        _seen.add(key)
    path = log_path()
    if path is None:
        return None
    if once and any((e["kind"], e["coord"], e.get("where", "")) == key[:3] for e in read(path)):
        return None
    s = Signal(kind, coord, version(), datetime.now(UTC).isoformat(timespec="seconds"), where, more)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock, open(path, "a") as f:
            f.write(s.line() + "\n")
    except OSError:
        return None
    return s


def missing_source(coord: str, source_kind: str, *, question: str = "", where: str = "") -> Signal | None:
    """A question the base could not answer, because no source holds the fact at `coord` (ADR-0072
    §3): written with the kind of source that would hold it and the question's words, kept locally."""
    if source_kind not in SOURCE_KINDS:
        from ..errors import fixed
        raise ValueError(fixed(f"unknown source kind {source_kind!r}", f"use one of {', '.join(SOURCE_KINDS)}"))
    if not (coord or "").strip():
        from ..errors import fixed
        raise ValueError(fixed("a missing source needs the fact's coordinate", "give it, e.g. Campaign.daily_cap"))
    return record("missing-source", coord.strip(), where,
                  extra={"source_kind": source_kind, "question": " ".join(question.split())})


def read(path: Path | None = None) -> list[dict[str, Any]]:
    """The signals in the log, oldest first; a line that does not parse is skipped."""
    path = path or log_path()
    if path is None or not path.is_file():
        return []
    out = []
    for ln in path.read_text().splitlines():
        try:
            e = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(e, dict) and e.get("kind") in KINDS and isinstance(e.get("coord"), str):
            out.append(e)
    return out


def _forget() -> None:
    """For tests: a new process, as far as once-per-process goes."""
    with _lock:
        _seen.clear()


__all__ = ["ENV", "KINDS", "LOG", "SOURCE_KINDS", "Signal", "log_path", "missing_source", "read", "record",
           "version"]
