"""One form for a coordinate (ADR-0072): where a fact lives.

- In the domain: `Object.property`, or a name (an object or an action), as the declaration spells it.
- In the organization's map, which Toprope does not define (ADR-0070): `<scheme>:<path>`, a lowercase
  scheme and a path with no spaces, e.g. `map:team/growth`.

Decisions' facts and `missing-source` signals take only these, so the same fact is counted and
linked as one coordinate wherever it is named.
"""
from __future__ import annotations

import re

from .errors import fixed

DOMAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?")
MAP = re.compile(r"[a-z][a-z0-9-]*:\S+")


def is_map(coord: str) -> bool:
    """A coordinate of the organization's map, not the domain's."""
    return MAP.fullmatch(coord) is not None


def check(coord: str) -> str:
    """The coordinate, stripped, or a ValueError naming the form."""
    c = (coord or "").strip()
    if DOMAIN.fullmatch(c) or MAP.fullmatch(c):
        return c
    raise ValueError(fixed(f"{coord!r} is not a coordinate",
                           "write `Object.property` or a name as the domain declares it, or `<scheme>:<path>` for the "
                           "organization's map (e.g. `map:team/growth`), with no spaces"))


__all__ = ["check", "is_map"]
