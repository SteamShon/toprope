"""A server's whole list: read page by page, and one question over it answered at the gate (ADR-0076)."""
from __future__ import annotations

import time
from datetime import UTC, datetime
from decimal import Decimal
from math import isfinite
from typing import Any

from ..errors import fixed

QUERY = "_query"     # the tool that answers one question over what `<tool>` lists
PAGES = 100          # pages one read of a list may take
SECONDS = 60.0       # and the time
ROWS = 100           # rows one answer shows
KEYS = {"list", "id", "items", "page", "pages", "query"}
TESTS = {"not", "in", "contains", "at_least", "at_most"}
NUMBERS = ("integer", "number")


class ListError(RuntimeError):
    """The list could not be read whole. The message names its fix; nothing was recorded."""


def check_shape(obj: str, spec: Any) -> None:
    """Raises ValueError, with its fix, when one entry of the binding's `sync` is not one."""
    if not (isinstance(spec, dict) and {"list", "id"} <= set(spec) <= KEYS):
        raise ValueError(fixed(f"`sync` maps {obj} to `{{list: <read tool>, id: <field>}}`, and may add {', '.join(sorted(KEYS - {'list', 'id'}))}",
                     "give the read tool that lists them and the field that holds the id"))
    if not all(isinstance(spec[k], str) and spec[k] for k in KEYS - {"query"} if k in spec):
        raise ValueError(fixed(f"`sync` of {obj}: each of list, id, items, page and pages is a name", "write the tool's, field's or argument's name"))
    if not isinstance(spec.get("query", False), bool):
        raise ValueError(fixed(f"`sync` of {obj}: `query` is not true or false", "write `query: true` to offer the question tool, or leave it out"))
    if ("page" in spec) != ("pages" in spec):
        raise ValueError(fixed(f"`sync` of {obj}: `page` and `pages` go together",
                     "name both: the argument that takes the page number, and the answer's field with the number of pages"))


def tool_problems(sync: dict[str, dict[str, Any]], bound: Any, tools: dict[str, Any]) -> list[str]:
    """What the server's own tools say against the binding's `sync`."""
    out, seen = [], set()
    for obj, spec in sync.items():
        name, page = spec["list"], spec.get("page")
        if (up := tools.get(name)) is None:
            if name not in bound:                        # a bound one is named already
                out.append(fixed(f"sync lists {obj} with {name}, which the upstream server does not offer",
                                 f"use one of {', '.join(sorted(tools))}"))
            continue
        args = (up.input_schema or {}).get("properties") or {}
        if page and page not in args:
            out.append(fixed(f"sync of {obj}: {name} takes no `{page}` argument", "name the argument that takes the page number"))
        if not spec.get("query"):
            continue
        if name not in bound and getattr(getattr(up, "annotations", None), "read_only_hint", None) is not True:
            out.append(fixed(f"sync of {obj} has `query: true`, but the server does not mark {name} read-only (readOnlyHint)",
                             "name a read tool, or leave `query` out"))
        if not page and "page" in args:
            out.append(fixed(f"sync of {obj} has `query: true`, and {name} takes a `page`, so it may answer with a part",
                             "add `page: page` and `pages: <the answer's field with the number of pages>`"))
        if f"{name}{QUERY}" in tools:
            out.append(fixed(f"sync of {obj} has `query: true`, but the server has a tool named {name}{QUERY} of its own",
                             "leave `query` out"))
        if name in seen:
            out.append(fixed(f"sync asks for {name}{QUERY} twice, for {obj} too", "keep `query: true` on one of them"))
        seen.add(name)
    return out


def read_all(upstream: Any, obj: str, spec: dict[str, Any], seconds: float = SECONDS, most: int = PAGES) -> tuple[list[dict[str, Any]], bool]:
    """Every row the list tool gives, each id once, and whether the list was seen to change while it was
    read. Never a part: raises ListError if a page fails, or the whole takes too many pages or too long."""
    from . import answer
    name, until = spec["list"], time.monotonic() + seconds
    rows: dict[str, dict[str, Any]] = {}
    n, last, moved = 1, None, False
    while True:
        left = until - time.monotonic()
        if left <= 0:
            raise ListError(fixed(f"{name}: reading every page took over {seconds:.0f} seconds ({n - 1} of {last} read)",
                                  "ask the server's own tool for less; no partial answer is given"))
        try:
            res = upstream.within(left).call(name, {spec["page"]: n} if "page" in spec else {})
        except Exception as e:                                    # noqa: BLE001 - no answer: no partial one either
            raise ListError(fixed(f"{name}: page {n} got no answer ({type(e).__name__}: {e})",
                                  "ask again when the server answers; no partial answer is given")) from None
        data = answer(res)
        if getattr(res, "is_error", False):
            raise ListError(fixed(f"{name} could not list {obj}: {data.get('result')}", "check the list tool on the server, then ask again"))
        if "items" in spec:
            items = data.get(spec["items"])
        else:
            items = data["items"] if isinstance(data.get("items"), list) else data.get("result")
        if not isinstance(items, list):
            raise ListError(fixed(f"{name} did not answer with a list of {obj}",
                                  "name the field that holds it with `items:` in the binding's `sync`, or make it return `{items: [...]}`"))
        before = set(rows)
        for item in items:
            oid = item.get(spec["id"]) if isinstance(item, dict) else None
            if oid is None:
                rows[f"\0{n}/{len(rows)}"] = {"\0": item}         # the caller says what a row without an id means
                continue
            moved = moved or str(oid) in rows
            rows[str(oid)] = item
        if items and n > 1 and set(rows) == before:               # the argument does not turn the page, or the list moved
            raise ListError(fixed(f"{name}: page {n} gave only rows of the pages before it",
                                  f"check that `{spec['page']}` takes the page number; if the list is changing, ask again"))
        if "page" not in spec:
            of = data.get("pages")
            if isinstance(of, int) and not isinstance(of, bool) and of > 1:
                raise ListError(fixed(f"{name} answered with one of {of} pages",
                                      "add `page:` and `pages:` to the binding's `sync`, so that every page is read"))
            return list(rows.values()), moved
        of = data.get(spec["pages"])
        if not isinstance(of, int) or isinstance(of, bool):
            raise ListError(fixed(f"{name} did not say how many pages there are (`{spec['pages']}`)",
                                  "name the answer's field with the number of pages in the binding's `sync`"))
        if last is not None and of < last:                        # a row may have moved to a page already read
            raise ListError(fixed(f"{name}: the list got shorter while it was read, so a row may have been missed",
                                  "ask again; no partial answer is given"))
        moved, last = moved or last not in (None, of), of
        if of > most:
            raise ListError(fixed(f"{name} has {of} pages, over the {most} one read may take",
                                  "ask the server's own tool for less; no partial answer is given"))
        if n >= of:
            return list(rows.values()), moved
        n += 1


# -- the question -------------------------------------------------------------------------------------------
def _kind(spec: Any) -> str:
    return "enum" if spec.enum else spec.type


def _value(name: str, spec: Any, v: Any) -> Any:
    """`v` as it is compared, or ValueError when it is not one of the property's kind."""
    kind = _kind(spec)
    if kind == "datetime" and isinstance(v, str):
        try:
            at = datetime.fromisoformat(v)
        except ValueError:
            at = None
        if at is not None:
            return at if at.tzinfo else at.replace(tzinfo=UTC)
    if (kind == "enum" and v in spec.enum) or (kind == "string" and isinstance(v, str)) or (
            kind == "boolean" and isinstance(v, bool)) or (
            kind in NUMBERS and isinstance(v, (int, float)) and not isinstance(v, bool) and isfinite(v)):
        return v
    raise ValueError(fixed(f"{name} is {', '.join(spec.enum) if spec.enum else ('an ' if kind == 'integer' else 'a ') + kind}, not {v!r}", "use a value of that kind"))


def _tests(name: str, spec: Any, asked: Any) -> list[tuple[str, Any]]:
    """What `where` asks of one property, as (test, value) pairs."""
    if not isinstance(asked, dict):
        return [("is", None if asked is None else _value(name, spec, asked))]
    if not asked or not set(asked) <= TESTS:
        raise ValueError(fixed(f"`where` of {name}: {', '.join(sorted(set(asked) - TESTS)) or 'nothing'} is not a test",
                               f"give a value, or one or more of {', '.join(sorted(TESTS))}"))
    out: list[tuple[str, Any]] = []
    for test, v in asked.items():
        if test == "in":
            if not isinstance(v, list):
                raise ValueError(fixed(f"`where` of {name}: `in` takes a list", "give the values it may be, as a list"))
            v = [None if x is None else _value(name, spec, x) for x in v]
        elif test == "contains":
            if _kind(spec) != "string" or not isinstance(v, str):
                raise ValueError(fixed(f"`where` of {name}: `contains` looks for text in text", "use it on a string property, with a string"))
            v = v.casefold()
        elif test in ("at_least", "at_most"):
            if _kind(spec) not in (*NUMBERS, "datetime"):
                raise ValueError(fixed(f"`where` of {name}: `{test}` compares numbers and times", "use a value, `not` or `in`"))
            v = _value(name, spec, v)
        else:
            v = None if v is None else _value(name, spec, v)
        out.append((test, v))
    return out


def _holds(test: str, have: Any, want: Any) -> bool:
    if test == "is":
        return have == want
    if test == "not":
        return have != want
    if test == "in":
        return have in want
    if have is None:
        return False
    if test == "contains":
        return want in have.casefold()
    return have >= want if test == "at_least" else have <= want


def ask(d: Any, obj: str, spec: dict[str, Any], upstream: Any, question: dict[str, Any], may_read: Any,
        text_numbers: bool = False) -> dict[str, Any]:
    """The answer to one question over the whole list, as the server has it now. `may_read(property)` says
    what the caller may see: a hidden one can be neither shown, filtered on nor summed (ADR-0073). Raises
    ValueError for a question that does not fit, before anything is read, and ListError otherwise."""
    from . import typed
    from ..decl.models import Property
    key, props = spec["id"], dict(d.objects[obj].properties)
    props[key] = Property(type="string")                          # the id, under the server's name for it
    where, show, total = question.get("where"), question.get("show"), question.get("total")
    where = {} if where is None else where
    if not isinstance(where, dict) or not all(x is None or isinstance(x, list) for x in (show, total)):
        raise ValueError(fixed("`where` is an object, and `show` and `total` are lists of property names", "ask again in that shape"))
    for p in [*where, *(show or []), *(total or [])]:
        if not isinstance(p, str) or p not in props:
            raise ValueError(fixed(f"{obj} has no property {p!r}", f"use one of {', '.join(p for p in props if p == key or may_read(p))}"))
        if p != key and not may_read(p):
            raise ValueError(fixed(f"{obj}.{p} is hidden from you", "ask someone who may read it"))
    tests = {p: _tests(p, props[p], v) for p, v in where.items()}
    if bad := [p for p in total or [] if props[p].type not in NUMBERS]:
        raise ValueError(fixed(f"`total` adds up numbers, and {', '.join(bad)} is not one", "name number properties, or `[]` for only the count"))

    rows, moved = read_all(upstream, obj, spec)
    if any("\0" in r for r in rows):
        raise ListError(fixed(f"{spec['list']} gave a row with no `{key}`", "name the field that holds the id in the binding's `sync`"))
    used = [*dict.fromkeys([*where, *(total or [])])]
    for p in dict.fromkeys([*used, *(show or [])]):
        if p != key and rows and not props[p].optional and any(r.get(p) is None for r in rows):
            raise ListError(fixed(f"{spec['list']} does not give every row's {p}, which the declaration says each {obj} has",
                                  "ask without it, or read the objects one by one"))
    found, sums = [], {p: Decimal(0) for p in total or []}
    without = dict.fromkeys(sums, 0)
    for r in rows:
        have = {}
        for p in used:
            v = str(r[key]) if p == key else typed(r.get(p), props[p].type) if text_numbers else r.get(p)
            try:
                have[p] = None if v is None else _value(p, props[p], v)
            except ValueError:                                    # never left out in silence: it may be one that counts
                raise ListError(fixed(f"{spec['list']}: {r[key]} has {p}={v!r}, which is not a valid "
                                      f"{props[p].type or 'one of ' + ', '.join(props[p].enum)}",
                                      "correct the list tool or the declaration; until then ask without it")) from None
        if not all(_holds(t, have[p], v) for p, ts in tests.items() for t, v in ts):
            continue
        found.append(r)
        for p in sums:
            if have[p] is None:
                without[p] += 1
            else:
                sums[p] += Decimal(str(have[p]))
    out: dict[str, Any] = {"count": len(found)}
    if total:
        out["total"] = {p: int(s) if s == s.to_integral_value() else float(s) for p, s in sums.items()}
        if any(without.values()):
            out["without"] = {p: n for p, n in without.items() if n}
    if show is not None or total is None:
        names = [p for p in (show if show is not None else d.objects[obj].properties) if p != key and may_read(p)]
        out["rows"] = [{key: r[key], **{p: typed(r[p], props[p].type) if text_numbers else r[p] for p in names if p in r}}
                       for r in found[:ROWS]]
        if len(found) > ROWS:
            out["more"] = len(found) - ROWS
    if moved:
        out["changed_while_read"] = True
    return out


def describe(d: Any, obj: str, spec: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The question tool's description and input schema, from the declaration's own words."""
    o = d.objects[obj]
    kinds = {spec["id"]: "the id", **{p: f"one of {', '.join(x.enum)}" if x.enum else str(x.type) for p, x in o.properties.items()
                                      if p != spec["id"]}}
    names = {"type": "array", "items": {"type": "string", "enum": list(kinds)}}
    about = (f"Answers one question over every {obj} the server lists, as it is now: use it to count, add up or find some, in place of "
             f"reading {spec['list']}. {(o.description or '').strip()}").strip()
    return about + (" It answers with the count, and with `rows` (at most 100; `more` says how many were left out) or `total`. "
                    "Example: " + _example(o, spec["id"])), {
        "type": "object", "additionalProperties": False, "properties": {
            "where": {"type": "object", "additionalProperties": False, "properties": {p: {"description": k} for p, k in kinds.items()},
                      "description": "What must hold, all of it. For each property a value, or tests: {\"not\": v}, {\"in\": [v, w]}, "
                                     "{\"contains\": \"text\"} (upper or lower case), {\"at_least\": n}, {\"at_most\": n}. "
                                     "null is a missing value."},
            "show": {**names, "description": "The properties to return for each; the id always comes. All of them if left out."},
            "total": {**names, "description": "Number properties to add up, instead of rows. [] only counts."}}}


def _example(o: Any, key: str) -> str:
    import json
    enum = next(((p, x.enum[0]) for p, x in o.properties.items() if x.enum), None)
    number = next((p for p, x in o.properties.items() if x.type in NUMBERS), None)
    return json.dumps({**({"where": {enum[0]: enum[1]}} if enum else {}), **({"total": [number]} if number else {"show": [key]})})
