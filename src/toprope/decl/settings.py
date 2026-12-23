"""Settings a domain opens for its operators (ADR-0069 §2, §2a).

A domain declares a knob with its range and default; its rules read `settings.<name>`. A policy
sets a value in the range or narrows the range, and never widens it; stacked policies narrow in
turn, and ranges that do not meet are refused at load, naming both layers. Loading inlines each
setting's value into the declaration's expressions, and resolves a matrix cell that names a
boolean setting (`{to: reviewing, when: review_first}`, or `unless:`): when the setting is off,
the cell refuses, so an optional stage is off for that operator. Every surface then runs the
resolved declaration unchanged.

The harness also runs the domain at the bounds of each range still open (`corners`), so what the
domain's checks prove holds for every value an operator may set.
"""
from __future__ import annotations

import copy
import itertools
import re
from typing import Any, Literal

from ..errors import fixed
from .models import Setting, Strict

REF = re.compile(r"\bsettings\.([A-Za-z_][A-Za-z0-9_]*)\b")
PROSE = {"reason", "description", "says", "deny", "glossary", "purpose", "quote", "summary"}
MAX_CORNERS = 16


class SettingSpec(Strict):
    """A knob the domain opens."""

    type: Literal["integer", "number", "boolean"]
    min: float | None = None
    max: float | None = None
    default: Any = None
    says: str | None = None


def _bad(msg: str, fix: str) -> ValueError:
    return ValueError(fixed(msg, fix))


def _spec(name: str, raw: Any) -> SettingSpec:
    s = SettingSpec.model_validate(raw)
    if s.type == "boolean":
        if s.min is not None or s.max is not None:
            raise _bad(f"setting `{name}` is boolean and has a range", "drop `min` and `max`")
        if s.default is None:
            s.default = False
        if not isinstance(s.default, bool):
            raise _bad(f"setting `{name}`: default {s.default!r} is not true or false", "write `default: false`")
        return s
    if s.min is None or s.max is None or s.min > s.max:
        raise _bad(f"setting `{name}` needs `min` <= `max`", "declare the range an operator may choose from, "
                   "e.g. `{type: integer, min: 0, max: 50, default: 0}`")
    if s.default is None or not (s.min <= s.default <= s.max):
        raise _bad(f"setting `{name}`: default {s.default!r} is outside {s.min:g}..{s.max:g}",
                   "give a default inside the range")
    return s


def _literal(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return repr(v) if isinstance(v, float) else str(v)


def _typed(t: str, v: Any) -> Any:
    return int(v) if t == "integer" and isinstance(v, float) and v.is_integer() else v


def narrow(specs: dict[str, SettingSpec], layers: list[tuple[str, dict[str, Any]]]) -> dict[str, Setting]:
    """Each setting after every layer has narrowed it, in order."""
    out: dict[str, Setting] = {}
    for name, s in specs.items():
        if s.type == "boolean":
            out[name] = Setting(type="boolean", value=s.default, min=False, max=True, says=s.says)
        else:
            out[name] = Setting(type=s.type, value=_typed(s.type, s.default), min=_typed(s.type, s.min),
                                max=_typed(s.type, s.max), says=s.says)
    for layer, values in layers:
        for name, v in values.items():
            cur = out.get(name)
            if cur is None:
                raise _bad(f"policy {layer} sets `{name}`, which the domain does not open",
                           f"use one of its settings: {', '.join(sorted(out)) or '(none)'}, or ask the domain's "
                           "owner to open it (`toprope-gaps`)")
            lo, hi = (v.get("min", cur.min), v.get("max", cur.max)) if isinstance(v, dict) else (v, v)
            if cur.type == "boolean":
                if not isinstance(lo, bool) or not isinstance(hi, bool):
                    raise _bad(f"policy {layer}: setting `{name}` is true or false, not {v!r}", "write true or false")
                if cur.min == cur.max and lo != cur.min:
                    raise _bad(f"policy {layer} sets `{name}` to {_literal(lo)}, but {cur.set_by} fixed it to "
                               f"{_literal(cur.min)}", f"leave `{name}` to {cur.set_by}, or change it there")
            elif isinstance(lo, bool) or not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)):
                raise _bad(f"policy {layer}: setting `{name}` takes a number or `{{min, max}}`, not {v!r}",
                           f"write a value in {cur.min}..{cur.max}")
            elif lo > hi or lo < cur.min or hi > cur.max:
                raise _bad(f"policy {layer} asks `{name}` for {_literal(lo)}..{_literal(hi)}, outside "
                           f"{_literal(cur.min)}..{_literal(cur.max)} set by {cur.set_by}",
                           "a policy only narrows a setting: choose inside that range, or change the layer that set it")
            value = cur.value if lo <= cur.value <= hi else lo
            out[name] = Setting(type=cur.type, value=_typed(cur.type, value if lo != hi else lo),
                                min=_typed(cur.type, lo), max=_typed(cur.type, hi), says=cur.says, set_by=f"policy {layer}")
    return out


def _inline(x: Any, values: dict[str, Any], key: str | None = None,
            declared: dict[str, str] | None = None) -> Any:
    if isinstance(x, dict):
        return {k: (v if k in PROSE else _inline(v, values, k, declared)) for k, v in x.items()}
    if isinstance(x, list):
        return [_inline(v, values, key, declared) for v in x]
    if isinstance(x, str) and "settings." in x:
        def sub(m: re.Match[str]) -> str:
            if m.group(1) not in values:
                raise _bad(f"`{x}` reads `settings.{m.group(1)}`, which the domain does not declare",
                           f"declare it under `settings:`, or use one of: {', '.join(sorted(values)) or '(none)'}")
            return _literal(values[m.group(1)])
        out = REF.sub(sub, x)
        if declared is not None:
            declared[out] = x
        return out
    return x


def _cells(raw: dict[str, Any], st: dict[str, Setting]) -> None:
    for obj, tr in (raw.get("transitions") or {}).items():
        for state, row in (tr.get("matrix") or {}).items():
            for action, cell in list(row.items()):
                if not isinstance(cell, dict) or not ({"when", "unless"} & set(cell)):
                    continue
                name = cell.get("when", cell.get("unless"))
                s = st.get(name)
                if s is None or s.type != "boolean":
                    raise _bad(f"{obj}.{state}.{action}: `when`/`unless` names `{name}`, which is not a boolean setting",
                               "name a setting declared `{type: boolean}`")
                on = bool(s.value) if "when" in cell else not s.value
                rest = {k: v for k, v in cell.items() if k not in ("when", "unless")}
                row[action] = rest if on else {"deny": f"Off for this operator: {s.says or name} (setting `{name}`)."}


def apply_settings(raw: dict[str, Any], layers: list[tuple[str, dict[str, Any]]],
                   assign: dict[str, Any] | None = None) -> dict[str, Any]:
    """`raw` with its settings narrowed by `layers`, then `assign` (the harness's corners), inlined.
    Under `_declared_checks` it keeps each changed expression as it was written, so a refusal can
    quote the rule as declared (`settings.window_days`) and say the value here."""
    specs = {k: _spec(k, v) for k, v in (raw.get("settings") or {}).items()}
    st = narrow(specs, layers + ([("harness", assign)] if assign else []))
    out = copy.deepcopy({k: v for k, v in raw.items() if k != "settings"})
    declared: dict[str, str] = {}
    out = _inline(out, {k: s.value for k, s in st.items()}, declared=declared)
    _cells(out, st)
    out["settings"] = {k: s.model_dump() for k, s in st.items()}
    out[DECLARED] = declared
    return out


DECLARED = "_declared_checks"   # each expression with its values put in -> as written (for refusals)


def corners(st: dict[str, Setting]) -> list[dict[str, Any]]:
    """Assignments at the bounds of every range still open, other than the one that runs."""
    open_ = {k: [s.min, s.max] for k, s in st.items() if s.min != s.max}
    if not open_:
        return []
    names = sorted(open_)
    combos = [dict(zip(names, c)) for c in itertools.product(*(open_[n] for n in names))]
    if len(combos) > MAX_CORNERS:          # every setting low, every high, and each one flipped alone
        lo = {n: open_[n][0] for n in names}
        hi = {n: open_[n][1] for n in names}
        combos = [lo, hi] + [{**lo, n: open_[n][1]} for n in names] + [{**hi, n: open_[n][0]} for n in names]
    running = {k: s.value for k, s in st.items()}
    out = []
    for c in combos:
        if any(c[k] != running[k] for k in c) and c not in out:
            out.append(c)
    return out


__all__ = ["Setting", "SettingSpec", "apply_settings", "corners", "narrow"]
