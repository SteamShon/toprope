"""A gap's proposal file: its coordinate, or on request an anonymous shape (ADR-0063 §4).

What leaves a repository is chosen by a rule, not by the person exporting, who cannot be relied
on to judge what is sensitive either:

- **Coordinate** (the default): the signal's kind, its coordinate, the versions and the counts.
  The coordinate names Toprope's part (or the domain's), never the company's.
- **Shape** (`--shape`, when the layer's maintainers ask for one): the coordinate, and the smallest
  part of the declaration that raised the signal, with
  - every name renamed (`Object A`, `p1`, `a1`, `s1`, `r1`, `x1`), the same name to the same
    placeholder, so the structure reads;
  - descriptions, reasons and every string literal dropped (`…`), numbers dropped (`N`);
  - expressions kept, with the renamed names.

  Only the declaration language's own words are kept: its keys (`actor`, `preconditions`, …), the
  check language's roots and functions (`target`, `count`, …), and its fixed values (`n/a`,
  `aggregate`, …). Fixtures are never included.

A shape can still identify its source (a structure only one company has). This is a guard
against mistakes, not a guarantee: the person reads the file before it is written.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, get_args, get_origin

from ..errors import fixed

FORMAT = 1
PROSE = {"description", "reason", "deny", "quote", "ref", "announcement", "problem", "definition",
         "rationale", "name", "title", "summary"}
KEEP_WORDS = {"target", "params", "actor", "old", "new", "answer", "and", "or", "not", "in", "true", "false",
              "null", "none", "count", "sum", "all", "any", "referrers", "subset", "same", "hours_since",
              "minutes_since", "now", "len", "id", "roles", "principal", "kind", "system", "person", "agent",
              "mcp", "kernel"}
KEEP_VALUES = {"n/a", "undecided", "proposed", "confirmed", "unknown", "aggregate", "cross", "human",
               "string", "integer", "number", "boolean", "datetime", "many-to-one", "one-to-many",
               "one-to-one", "many-to-many", "up", "down", "external:kernel", "system", "days", "hours", "minutes"}
TOKEN = re.compile(r"""'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|\d+(?:\.\d+)?|[A-Za-z_][A-Za-z0-9_-]*|\s+|.""")


def _schema_keys() -> set[str]:
    """Every key the declaration language defines: the fields and aliases of its models."""
    from pydantic import BaseModel

    from ..decl import models
    keys: set[str] = set()
    seen: set[type] = set()

    def walk(t: Any) -> None:
        if isinstance(t, type) and issubclass(t, BaseModel):
            if t in seen:
                return
            seen.add(t)
            for name, f in t.model_fields.items():
                keys.add(f.alias or name)
                keys.add(name)
                walk(f.annotation)
        for a in get_args(t) or ():
            walk(a)
        if get_origin(t) is not None:
            walk(get_origin(t))
    walk(models.Domain)
    return keys - {"from_"}


class Namer:
    """The same name to the same placeholder, by kind, first come first named."""

    PREFIX = {"object": "Object ", "property": "p", "state": "s", "action": "a", "role": "r", "other": "x"}

    def __init__(self, raw: dict[str, Any]):
        self.map: dict[str, str] = {}
        self.n = {k: 0 for k in self.PREFIX}
        self.kind: dict[str, str] = {}
        for o, ob in (raw.get("objects") or {}).items():
            self.kind.setdefault(o, "object")
            for p in (ob or {}).get("properties") or {}:
                self.kind.setdefault(p, "property")
        for o, tr in (raw.get("transitions") or {}).items():
            for st in (tr or {}).get("matrix") or {}:
                self.kind.setdefault(st, "state")
        for a in raw.get("actions") or {}:
            self.kind.setdefault(a, "action")
        for r in raw.get("roles") or []:
            self.kind.setdefault(r, "role")

    def __call__(self, name: str) -> str:
        if name not in self.map:
            k = self.kind.get(name, "other")
            self.n[k] += 1
            n = self.n[k]
            self.map[name] = (self.PREFIX[k] + (chr(64 + n) if n <= 26 else str(n))) if k == "object" \
                else f"{self.PREFIX[k]}{n}"
        return self.map[name]


def anon_text(text: str, name: Namer) -> str:
    """An expression with its names renamed, its strings and numbers dropped, the language's
    own words kept."""
    if text in KEEP_VALUES:
        return text
    out = []
    for t in TOKEN.findall(text):
        if t[:1] in "'\"":
            out.append("'…'")
        elif t[:1].isdigit():
            out.append("N")
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", t):
            out.append(t if t in KEEP_WORDS or t in KEEP_VALUES else name(t))
        else:
            out.append(t)
    return "".join(out)


def anon(v: Any, name: Namer, keys: set[str], key: str | None = None) -> Any:
    if isinstance(v, dict):
        return {(k if k in keys else name(str(k))): anon(x, name, keys, k if k in keys else None)
                for k, x in v.items()}
    if isinstance(v, list):
        return [anon(x, name, keys, key) for x in v]
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return "N"
    if isinstance(v, str):
        return "…" if key in PROSE else anon_text(v, name)
    return "…"


def _object_of(raw: dict[str, Any], section: str, ident: str) -> str | None:
    el = (raw.get(section) or {}).get(ident) if section != "invariants" else \
        next((i for i in raw.get("invariants") or [] if i.get("id") == ident), None)
    if not isinstance(el, dict):
        return None
    return el.get("target") or el.get("creates") or el.get("on")


def _parts(raw: dict[str, Any], kind: str, coord: str, places: list[str]) -> list[tuple[str, str]]:
    """The declaration's elements that raised the signal: (section, id)."""
    out: list[tuple[str, str]] = []
    if kind == "not-built":
        path = coord.split(":", 1)[1].split(".")
        if len(path) == 1:
            return [(path[0], "")] if raw.get(path[0]) is not None else []
        sec, rest = path[0], path[1:]
        for ident, el in (raw.get(sec) or {}).items() if isinstance(raw.get(sec), dict) else ():
            if _has(el, rest):
                out.append((sec, ident))
        if sec == "scenarios":
            out += [("scenarios", str(i)) for i, sc in enumerate(raw.get("scenarios") or []) if _has(sc, rest)]
        return out
    for p in places:
        head, sep, tail = p.partition(":")
        p = tail if sep and head.endswith((".yaml", ".yml")) else p
        if "." in p and p.split(".", 1)[0] in ("objects", "transitions", "actions", "invariants"):
            sec, ident = p.split(".")[:2]
            out.append((sec, ident))
        elif " " in p:
            what, ident = p.split(" ", 1)
            out.append(({"invariant": "invariants", "reaction": "reactions", "timer": "timers",
                         "operation": "operations", "reservation": "reservations"}.get(what, what), ident))
        else:
            out.append(("actions", p))
    return out


def _has(el: Any, path: list[str]) -> bool:
    if not path:
        return el is not None
    if isinstance(el, list):
        if path == ["external"]:          # actions.actor.external: an external actor in the list
            return any(isinstance(x, str) and x.startswith("external:") and x != "external:kernel" for x in el)
        return any(_has(x, path) for x in el)
    if not isinstance(el, dict):
        return False
    if path[0] in el:
        return _has(el[path[0]], path[1:])
    return any(_has(x, path) for x in el.values() if isinstance(x, (dict, list)))


def shape(raw: dict[str, Any], kind: str, coord: str, places: list[str]) -> dict[str, Any]:
    """The smallest part of `raw` that raised the signal, anonymous: each element, the object it
    acts on and that object's matrix."""
    keys = _schema_keys()
    name = Namer(raw)
    parts = _parts(raw, kind, coord, places)
    if not parts:
        raise ValueError(fixed(f"nothing in the declaration raises {coord}",
                               "give the declaration the signal came from with --domain, or export the coordinate only"))
    out: dict[str, Any] = {}
    objs: set[str] = set()
    for sec, ident in parts:
        if sec == "invariants":
            el = next((i for i in raw.get("invariants") or [] if i.get("id") == ident), None)
            if el is not None:
                out.setdefault("invariants", []).append(anon(el, name, keys))
        elif sec == "scenarios":
            out.setdefault("scenarios", []).append(anon((raw.get("scenarios") or [])[int(ident)], name, keys))
        elif ident == "":
            out[sec] = anon(raw.get(sec), name, keys)
        elif sec in ("objects", "transitions"):
            objs.add(ident)
        else:
            el = (raw.get(sec) or {}).get(ident)
            if el is not None:
                out.setdefault(sec, {})[name(ident)] = anon(el, name, keys)
        if (o := _object_of(raw, sec, ident)) in (raw.get("objects") or {}):
            objs.add(o)
    for o in sorted(objs):
        out.setdefault("objects", {})[name(o)] = anon({k: v for k, v in raw["objects"][o].items()
                                                        if k != "description"}, name, keys)
        if o in (raw.get("transitions") or {}):
            out.setdefault("transitions", {})[name(o)] = anon(raw["transitions"][o], name, keys)
    return out


def proposal(kind: str, coord: str, rows: list[dict[str, Any]], *, raw: dict[str, Any] | None = None) -> dict[str, Any]:
    """The proposal for one gap. `raw`, the declaration it came from, adds its shape."""
    from . import version
    from .report import LAYER
    if kind == "missing-source":
        raise ValueError(fixed(f"a missing source names your own fact ({coord}) and the question asked; it stays in "
                               "this repository (ADR-0072 §3)", "add the source to your workspace instead; nothing "
                               "upstream lacks it"))
    row = next((r for r in rows if r["kind"] == kind and r["coord"] == coord), None)
    if row is None:
        raise ValueError(fixed(f"no {kind} gap {coord} in the log", "copy the kind and coordinate from `toprope-gaps`"))
    p: dict[str, Any] = {"toprope-gap-proposal": FORMAT, "kind": kind, "coord": coord, "layer": LAYER[kind],
                         "framework": version(), "seen_in": row.get("version"), "runs": row["runs"],
                         "places": len(row["where"])}
    if raw is not None:
        p["shape"] = shape(raw, kind, coord, row["where"])
    return p


def default_out(kind: str, coord: str) -> Path:
    return Path(f"gap-{kind}-{re.sub(r'[^A-Za-z0-9]+', '-', coord).strip('-')}.yaml")


__all__ = ["Namer", "anon", "anon_text", "default_out", "proposal", "shape"]
