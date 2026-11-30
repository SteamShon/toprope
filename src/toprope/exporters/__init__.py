"""Exporters: a declaration in another format, with what that format cannot hold (ADR-0064 §3.5).

An exporter has a `kind` and `export(domain) -> Exported`: the text, and `lost`, one sentence per
part of the declaration the format has no place for. A package adds one through the entry point
group `toprope.exporters`, or code calls `register_exporter`; the built-in `linkml` registers the
same way. The declaration stays the one source of truth: an export is a view of it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..errors import fixed

GROUP = "toprope.exporters"


@dataclass
class Exported:
    text: str
    lost: list[str] = field(default_factory=list)


class Exporter(Protocol):
    kind: str

    def export(self, d: Any) -> Exported: ...


_EXPORTERS: dict[str, Any] = {}
_discovered = False


def register_exporter(e: Any) -> None:
    _EXPORTERS[e.kind] = e


def _discover() -> None:
    global _discovered
    if _discovered:
        return
    _discovered = True
    import sys
    from importlib.metadata import entry_points

    from .linkml import LinkMLExporter
    for ep in entry_points(group=GROUP):
        try:
            cls = ep.load()
            e = cls() if isinstance(cls, type) else cls
            _EXPORTERS.setdefault(e.kind, e)
        except (Exception, SystemExit) as err:  # noqa: BLE001 - one bad plugin is reported, not fatal
            print(f"warning: the {GROUP} plugin {ep.name} did not load: {err}", file=sys.stderr)
    _EXPORTERS.setdefault("linkml", LinkMLExporter())


def kinds() -> list[str]:
    _discover()
    return sorted(_EXPORTERS)


def exporter(kind: str) -> Any:
    _discover()
    if kind not in _EXPORTERS:
        raise LookupError(fixed(f"no exporter {kind!r}", f"use one of {', '.join(sorted(_EXPORTERS))}"))
    return _EXPORTERS[kind]


__all__ = ["Exported", "Exporter", "GROUP", "exporter", "kinds", "register_exporter"]
