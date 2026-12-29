"""A server's whole list: read page by page, and one question over it answered at the gate (ADR-0076)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fractions import Fraction
from math import isfinite
from typing import Any

from ..errors import fixed

QUERY = "_query"     # the tool that answers one question over what `<tool>` lists
PAGES = 100          # pages one read of a list may take
SECONDS = 60.0       # and the time
ROWS = 100           # rows one answer shows
SYNC = (600.0, 10_000)   # seconds and pages `--sync` may take to read one list: nobody waits for it
# How an answer says that it is not the whole, whatever the binding knows of its pages.
MORE = ("next_cursor", "nextCursor", "next_page_token", "nextPageToken", "has_more", "hasMore", "has_next", "hasNext")
PAGE_COUNTS = ("pages", "total_pages", "totalPages", "page_count", "pageCount")
TOTALS = ("total_count", "totalCount", "total")
PARTS = {"offset", "limit", "skip", "after", "starting_after", "per_page", "perpage", "size", "count", "first", "top",
         "take", "start", "startat", "start_index", "startindex", "max_results", "maxresults", "max_items", "maxitems", "marker", "num_results", "startingafter"}   # arguments of one
FLAGS = {"query": "to offer the question tool", "before_sums": "to read the list before a call whose rules add up its objects"}
KEYS = {"list", "id", "items", "page", "pages", *FLAGS}
TESTS = {"not", "in", "contains", "at_least", "at_most"}
NUMBERS = ("integer", "number")


class ListError(RuntimeError):
    """The list could not be read whole. The message names its fix; nothing was recorded."""


def check_shape(obj: str, spec: Any) -> None:
    """Raises ValueError, with its fix, when one entry of the binding's `sync` is not one."""
    if not (isinstance(spec, dict) and {"list", "id"} <= set(spec) <= KEYS):
        raise ValueError(fixed(f"`sync` maps {obj} to `{{list: <read tool>, id: <field>}}`, and may add {', '.join(sorted(KEYS - {'list', 'id'}))}",
                     "give the read tool that lists them and the field that holds the id"))
    if not all(isinstance(spec[k], str) and spec[k] for k in KEYS - set(FLAGS) if k in spec):
        raise ValueError(fixed(f"`sync` of {obj}: each of list, id, items, page and pages is a name", "write the tool's, field's or argument's name"))
    for k, what in FLAGS.items():
        if not isinstance(spec.get(k, False), bool):
            raise ValueError(fixed(f"`sync` of {obj}: `{k}` is not true or false", f"write `{k}: true` {what}, or leave it out"))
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
        if not (flags := [k for k in FLAGS if spec.get(k)]):
            continue
        flag = flags[0]
        if name not in bound and getattr(getattr(up, "annotations", None), "read_only_hint", None) is not True:
            out.append(fixed(f"sync of {obj} has `{flag}: true`, but the server does not mark {name} read-only (readOnlyHint)",
                             f"name a read tool, or leave `{flag}` out"))
        if not page and (part := sorted(a for a in args if a.lower() in PARTS or "cursor" in a.lower() or a.lower().startswith("page") or a.lower().endswith("token"))):
            out.append(fixed(f"sync of {obj} has `{flag}: true`, and {name} takes {', '.join(part)}, so it may answer with a part",
                             "add `page:` (the argument that takes the page number) and `pages:` (the answer's field with the number "
                             f"of pages); if the server pages in another way, leave `{flag}` out"))
        if need := sorted(set((up.input_schema or {}).get("required") or []) - {page}):
            out.append(fixed(f"sync of {obj} has `{flag}: true`, and {name} needs {', '.join(need)}, which the gate does not give",
                             f"use a list tool that needs no argument but the page, or leave `{flag}` out"))
        if not spec.get("query"):
            continue
        if f"{name}{QUERY}" in tools:
            out.append(fixed(f"sync of {obj} has `query: true`, but the server has a tool named {name}{QUERY} of its own",
                             "leave `query` out"))
        if name in seen:
            out.append(fixed(f"sync asks for {name}{QUERY} twice, for {obj} too", "keep `query: true` on one of them"))
        seen.add(name)
    return out


class _Moved(ListError):
    """The list changed under the read, so a row may have been missed. Reading again may settle it."""

    def __init__(self, message: str, read: Read) -> None:
        super().__init__(message)
        self.read = read


class _Stuck(_Moved):
    """Page 2 is page 1 again: the argument does not turn the page, or a page of rows came in front."""


@dataclass
class Read:
    """One pass over every page. `rows` by id, the last one read of each; `bare` those with no id."""
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    bare: list[Any] = field(default_factory=list)
    twice: str | None = None        # an id given twice on one page: it does not tell the rows apart
    moved: str | None = None        # an id that came on two pages: another row may have been missed
    grew: bool = False              # more pages, or a higher total, at the end than at the start
    tail: bool = False              # the last page came empty
    seen: int = 0
    short: str | None = None        # what the server says it holds, when that is more than came


def _whole(v: Any) -> int | None:
    """A whole number, also when the server writes it as text."""
    if isinstance(v, str) and v.isascii() and v.isdigit():
        return int(v)
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _more(data: dict[str, Any], paged: bool) -> str | None:
    """What an answer itself says of rows it does not hold, when it is taken for the whole or the last."""
    for k in MORE:
        v = data.get(k)
        if v and not (isinstance(v, str) and v.strip().lower() in ("", "0", "false", "no", "none", "null")):
            return k
    return None if paged else next((k for k in PAGE_COUNTS if (_whole(data.get(k)) or 0) > 1), None)


def _total(data: dict[str, Any], size: int, of: int, paged: bool) -> tuple[str, int] | None:
    """How many rows the server says it holds. `total` may be something else, such as a sum of money: where the
    list has pages, it is taken for a number of rows only if that many rows would fill that many pages."""
    for k in TOTALS:
        v = _whole(data.get(k))
        if v is not None and (k != "total" or not paged or size and of in (-(-v // size), v // size + 1)):
            return k, v
    return None


def read_once(upstream: Any, obj: str, spec: dict[str, Any], until: float, most: int, seconds: float) -> Read:
    from . import answer
    name, paged = spec["list"], "page" in spec
    r, n, last, held, page1, size = Read(), 1, None, None, [], 0
    while True:
        left = until - time.monotonic()
        if left <= 0:
            raise ListError(fixed(f"{name}: reading every page took over {seconds:.0f} seconds ({n - 1} of {last} read)",
                                  "ask the server's own tool for less; no partial answer is given"))
        try:
            res = upstream.within(left).call(name, {spec["page"]: n} if paged else {})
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
        r.seen += len(items)
        here: set[str] = set()
        for item in items:
            oid = item.get(spec["id"]) if isinstance(item, dict) else None
            if oid is None:
                r.bare.append(item)
                continue
            oid = str(oid)
            if oid in here:
                r.twice = r.twice or oid
            elif oid in r.rows:
                r.moved = r.moved or oid
            here.add(oid)
            r.rows[oid] = item
        of = _whole(data.get(spec["pages"])) if paged else 1
        if of is None:
            raise ListError(fixed(f"{name} did not say how many pages there are (`{spec['pages']}`)",
                                  "name the answer's field with the number of pages in the binding's `sync`"))
        if last is not None and of < last:
            raise _Moved(fixed(f"{name}: the list got shorter while it was read, so a row may have been missed",
                               "ask again; no partial answer is given"), r)
        if n == 1:
            page1 = items
        elif n == 2 and items and items == page1:
            raise _Stuck(fixed(f"{name}: page 2 is page 1 again", f"check that `{spec['page']}` is the argument that takes the page number"), r)
        total = _total(data, size := max(size, len(items)), of, paged)
        if held is not None and total is not None and total[1] < held:
            raise _Moved(fixed(f"{name}: rows were removed while it was read (`{total[0]}` went from {held} to {total[1]}), so one may "
                               "have been missed", "ask again; no partial answer is given"), r)
        if total is not None:
            r.grew, held, told = r.grew or held is not None and total[1] > held, total[1], total[0]
        if not items and n < of:
            raise _Moved(fixed(f"{name}: page {n} of {of} came empty, so rows may be missing", "ask again; no partial answer is given"), r)
        r.tail = not items and of > 1
        r.grew, last = r.grew or last not in (None, of), of
        if of > most:
            raise ListError(fixed(f"{name} has {of} pages, over the {most} one read may take",
                                  "ask the server's own tool for less; no partial answer is given"))
        if n >= of:
            if why := _more(data, paged):
                raise ListError(fixed(f"{name} says there is more than it gave (`{why}`)",
                                      "add `page:` and `pages:` to the binding's `sync` if the server pages by number; "
                                      "a list that pages in another way cannot be read whole yet"))
            if held is not None and held > r.seen:
                r.short = f"`{told}` is {held}, and {r.seen} came"
            return r
        n += 1


def read_whole(upstream: Any, obj: str, spec: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """Every row the list holds, and whether it grew at its end meanwhile. When rows moved between pages it
    reads once more, in the same time. Raises ListError rather than give a part."""
    name, until = spec["list"], time.monotonic() + SECONDS
    tail = None
    for again in (True, False):
        try:
            r = read_once(upstream, obj, spec, until, PAGES, SECONDS)
        except _Moved:
            if again:
                continue
            raise
        if r.bare:
            raise ListError(fixed(f"{name} gave a row with no `{spec['id']}`", "name the field that holds the id in the binding's `sync`"))
        if r.twice:
            raise ListError(fixed(f"{name} gave two rows with `{spec['id']}` {r.twice} on one page", "name the field that tells the rows apart as "
                                  "`id` in the binding's `sync`"))
        if r.tail and not (r.moved or r.short) and tail != set(r.rows):    # some servers end so; then it stays so
            if again:
                tail = set(r.rows)
                continue
            raise ListError(fixed(f"{name}: the last page came empty, and the list changed when it was read again", "ask again when the list is quiet"))
        if not (r.moved or r.short):
            return list(r.rows.values()), r.grew
    raise ListError(fixed(f"{name}: " + (f"{r.moved} came on two pages, so another row may have been missed" if r.moved
                                         else f"rows are missing ({r.short})"),
                          "ask again when the list is quiet; if it always says this, check that the binding's `page` names the argument that "
                          "takes the page number and `id` the field that tells the rows apart, or leave `query` out (as also if the server's `total` "
                          "is not a number of rows)"))


def read_known(upstream: Any, obj: str, spec: dict[str, Any], known: Any) -> tuple[Read, bool]:
    """For `--sync`: every row that came, and whether one may have been missed. A paged list is read again when a
    reading was not sure or one of `known` did not come, three times at most. Only what two sure readings lack is missing."""
    all_, sure, stuck = Read(), [], 0                             # the ids of each sure reading
    for _ in range(3):
        try:
            r = read_once(upstream, obj, spec, time.monotonic() + SYNC[0], SYNC[1], SYNC[0])
            if "page" not in spec and (r.short or "").startswith("`total` "):
                r.short = None                                    # it may be a sum of money, and would silence `missing` for good
            if not (r.moved or r.short):
                sure.append(set(r.rows))
        except _Moved as e:
            r = e.read                                            # what came is the server's all the same
            stuck += isinstance(e, _Stuck)
            if stuck == 3:
                raise
        all_.rows |= r.rows
        all_.bare = r.bare or all_.bare
        if "page" not in spec:
            return all_, not sure
        if sure and not r.tail and set(known) <= set(all_.rows):
            return all_, False
        if len(sure) == 2:
            return all_, r.tail and sure[0] != sure[1]            # an empty last page is the server's way if it stays so
    return all_, True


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
            kind in NUMBERS and isinstance(v, int) and not isinstance(v, bool)) or (
            kind == "number" and isinstance(v, float) and isfinite(v)):
        return v
    raise ValueError(fixed(f"{name} is {', '.join(spec.enum) if spec.enum else ('an ' if kind == 'integer' else 'a ') + kind}, not {v!r}", "use a value of that kind"))


def _tests(name: str, spec: Any, asked: Any, plain: Any) -> list[tuple[str, Any]]:
    """What `where` asks of one property, as (test, value) pairs."""
    if not isinstance(asked, dict):
        return [("is", None if asked is None else _value(name, spec, plain(name, asked)))]
    if not asked or not set(asked) <= TESTS:
        raise ValueError(fixed(f"`where` of {name}: {', '.join(sorted(set(asked) - TESTS)) or 'nothing'} is not a test",
                               f"give a value, or one or more of {', '.join(sorted(TESTS))}"))
    out: list[tuple[str, Any]] = []
    for test, v in asked.items():
        if test == "in":
            if not isinstance(v, list):
                raise ValueError(fixed(f"`where` of {name}: `in` takes a list", "give the values it may be, as a list"))
            v = [None if x is None else _value(name, spec, plain(name, x)) for x in v]
        elif test == "contains":
            if _kind(spec) != "string" or not isinstance(v, str):
                raise ValueError(fixed(f"`where` of {name}: `contains` looks for text in text", "use it on a string property, with a string"))
            v = v.casefold()
        elif test in ("at_least", "at_most"):
            if _kind(spec) not in (*NUMBERS, "datetime"):
                raise ValueError(fixed(f"`where` of {name}: `{test}` compares numbers and times", "use a value, `not` or `in`"))
            v = _value(name, spec, plain(name, v))
        else:
            v = None if v is None else _value(name, spec, plain(name, v))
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
    key, declared = spec["id"], d.objects[obj].properties
    props = {key: Property(type="string"), **declared}            # the id, under the server's name for it

    def seen(p: str) -> bool:
        return p not in declared or may_read(p)

    def value(p: str, v: Any) -> Any:                             # an id is compared as text, which a server may send as a number
        return str(v) if p == key and props[p].type == "string" and isinstance(v, int) and not isinstance(v, bool) else v
    where, show, total = question.get("where"), question.get("show"), question.get("total")
    where = {} if where is None else where
    if not isinstance(where, dict) or not all(x is None or isinstance(x, list) for x in (show, total)):
        raise ValueError(fixed("`where` is an object, and `show` and `total` are lists of property names", "ask again in that shape"))
    for p in [*where, *(show or []), *(total or [])]:
        if not isinstance(p, str) or p not in props:
            raise ValueError(fixed(f"{obj} has no property {p!r}", f"use one of {', '.join(p for p in props if seen(p))}"))
        if not seen(p):
            raise ValueError(fixed(f"{obj}.{p} is hidden from you", "ask someone who may read it"))
    tests = {p: _tests(p, props[p], v, value) for p, v in where.items()}
    if bad := [p for p in total or [] if props[p].type not in NUMBERS]:
        raise ValueError(fixed(f"`total` adds up numbers, and {', '.join(bad)} is not one", "name number properties, or `[]` for only the count"))

    rows, grew = read_whole(upstream, obj, spec)
    used = [*dict.fromkeys([*where, *(total or [])])]
    for p in dict.fromkeys([*used, *(show or [])]):
        if rows and not props[p].optional and any(r.get(p) is None for r in rows):
            raise ListError(fixed(f"{spec['list']} does not give every row's {p}, which the declaration says each {obj} has",
                                  "ask without it, or read the objects one by one"))
    found, sums = [], {p: Fraction(0) for p in total or []}
    without = dict.fromkeys(sums, 0)

    def read(r: dict[str, Any], p: str, compared: bool = True) -> Any:
        v = value(p, r.get(p))
        try:
            v = typed(v, props[p].type) if text_numbers else v
            if v is not None and not (props[p].type == "datetime" and isinstance(v, str) and not compared):
                checked = _value(p, props[p], v)
                return checked if compared else v
            return v
        except ValueError:                                        # never left out in silence: it may be one that counts
            raise ListError(fixed(f"{spec['list']}: {r[key]} has {p}={v!r}, which is not a valid "
                                  f"{props[p].type or 'one of ' + ', '.join(props[p].enum)}",
                                  "correct the list tool or the declaration; until then ask without it")) from None
    for r in rows:
        have = {p: read(r, p) for p in used}
        if not all(_holds(t, have[p], v) for p, ts in tests.items() for t, v in ts):
            continue
        found.append(r)
        for p in sums:
            if have[p] is None:
                without[p] += 1
            else:
                sums[p] += Fraction(str(have[p]))
    out: dict[str, Any] = {"count": len(found)}
    if total:
        try:
            out["total"] = {p: int(s) if s.denominator == 1 else float(s) for p, s in sums.items()}
        except OverflowError:
            raise ListError(fixed(f"{spec['list']}: the sum is too large to give", "add up fewer rows, with `where`")) from None
        if any(without.values()):
            out["without"] = {p: n for p, n in without.items() if n}
    if show is not None or total is None:
        names = [p for p in (show if show is not None else declared) if p != key and seen(p)]
        out["rows"] = [{**({key: r[key]} if seen(key) else {}), **{p: read(r, p, compared=False) for p in names if p in r}}
                       for r in found[:ROWS]]
        if len(found) > ROWS:
            out["more"] = len(found) - ROWS
    if grew:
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
    return about + (" It answers with the count, and with `rows` (at most 100; `more` says how many were left out) or `total` "
                    "(`without` counts those with no value). A list that cannot be read whole is an error. "
                    "Example: " + _example(o, spec["id"])), {
        "type": "object", "additionalProperties": False, "properties": {
            "where": {"type": "object", "additionalProperties": False, "properties": {p: {"description": k} for p, k in kinds.items()},
                      "description": "What must hold, all of it. For each property a value, or tests: {\"not\": v}, {\"in\": [v, w]}, "
                                     "{\"contains\": \"text\"} (upper or lower case), {\"at_least\": n}, {\"at_most\": n}. "
                                     "null is a missing value. A date without a time is its midnight, in UTC."},
            "show": {**names, "description": "The properties to return for each; the id always comes. All that the list gives if left out."},
            "total": {**names, "description": "Number properties to add up, instead of rows. [] only counts."}}}


def _example(o: Any, key: str) -> str:
    import json
    enum = next(((p, x.enum[0]) for p, x in o.properties.items() if x.enum), None)
    number = next((p for p, x in o.properties.items() if x.type in NUMBERS), None)
    return json.dumps({**({"where": {enum[0]: enum[1]}} if enum else {}), **({"total": [number]} if number else {"show": [key]})})
