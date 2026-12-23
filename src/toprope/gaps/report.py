"""What a repository's gaps are, and which layer fixes each (ADR-0063 §2, §3, §6)."""
from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Any

from ..errors import fixed
from . import read, record, version

LAYER = {"not-built": "framework", "left-out": "framework", "gap-error": "framework",
         "around-gate": "framework", "local-patch": "framework", "extends-domain": "domain",
         "missing-source": "sources"}

MEANWHILE = {
    "not-built": "leave the construct out of the declaration; it runs once Toprope builds it",
    "left-out:tla": "the harness still checks the element; TLC's second check does not cover it",
    "left-out:explore": "explore with a smaller world or depth, so the explorer finishes",
    "gap-error": "see the error's own fix in docs/errors.md",
    "around-gate": "keep doing it outside the gate; the gate does not see it",
    "local-patch": "keep the patch, pinned to this version",
    "extends-domain": "keep it in your declaration; it goes to the domain when another company needs it too",
    "missing-source": "ask the person who knows; add such a source to the workspace so the base can answer it next time",
}


def extends_domain(d: Any, base: Any) -> list[tuple[str, str]]:
    """What `d` adds to the objects `base` declares: (coordinate, where). The coordinate names the
    domain's element, never the addition; `where` names the addition and stays local."""
    out: list[tuple[str, str]] = []
    for o, bo in base.objects.items():
        if o not in d.objects:
            continue
        head = f"domain:{base.domain}:objects.{o}"
        out += [(f"{head}.properties", f"objects.{o}.properties.{p}")
                for p in sorted(set(d.objects[o].properties) - set(bo.properties))]
        if o in d.transitions:
            had = set(base.transitions[o].matrix) if o in base.transitions else set()
            out += [(f"{head}.states", f"transitions.{o}.{st}") for st in sorted(set(d.transitions[o].matrix) - had)]
        out += [(f"{head}.actions", f"actions.{a}") for a, act in sorted(d.actions.items())
                if a not in base.actions and act.object_type == o]
        had_inv = {i.id for i in base.invariants}
        out += [(f"{head}.invariants", f"invariants.{i.id}") for i in d.invariants
                if i.on == o and i.id not in had_inv]
    return out


def compare(decl: Path) -> dict[str, Any]:
    """Load a declaration and the domain it builds on, write an `extends-domain` signal for each
    addition, and say what was compared."""
    from ..decl import load_domain
    d = load_domain(decl)
    if d.builds_on is None:
        return {"builds_on": None}
    b = d.builds_on
    out: dict[str, Any] = {"builds_on": f"{b.domain}@{b.version}"}
    if b.from_ is None:
        out["problem"] = fixed(f"{decl}: `builds_on: {b.domain}@{b.version}` names no file",
                               "add `from: <the domain's declaration>` so the two can be compared")
        return out
    path = (decl.parent / b.from_).resolve()
    if not path.is_file():
        out["problem"] = fixed(f"{decl}: the domain's declaration {b.from_} does not exist",
                               "give `from:` the path of the domain's declaration, relative to this file")
        return out
    base = load_domain(path)
    if base.domain != b.domain:
        out["problem"] = fixed(f"{b.from_} declares the domain {base.domain}, not {b.domain}",
                               f"point `from:` at {b.domain}'s declaration, or name {base.domain} in `builds_on`")
        return out
    if base.version != b.version:
        out["newer" if base.version > b.version else "problem"] = (
            f"{b.from_} is {b.domain}@{base.version}; this declaration pins @{b.version}")
    found = extends_domain(d, base)
    for coord, where in found:
        record("extends-domain", coord, f"{decl.name}:{where}", once=True)
    out["additions"] = len(found)
    return out


def closes() -> dict[str, list[str]]:
    """The coordinates each framework release closes (ADR-0063 §6), as this version ships them."""
    from ..decl import load_yaml
    try:
        text = resources.files("toprope.gaps").joinpath("closes.yaml").read_text()
    except (FileNotFoundError, ModuleNotFoundError):
        return {}
    return {str(k): list(v or []) for k, v in (load_yaml(text) or {}).items()}


def _gap_fixes() -> dict[str, str]:
    """Each gap error's own fix, from the catalog's scan (in a checkout; empty if installed)."""
    from ..errors import scan
    try:
        return {r.gap: r.fix for r in scan() if r.gap and r.fix}
    except OSError:
        return {}


def _v(s: str) -> tuple[int, ...]:
    return tuple(int(x) if x.isdigit() else 0 for x in s.split("."))


def report(signals: list[dict[str, Any]] | None = None, closed: dict[str, list[str]] | None = None) -> list[dict[str, Any]]:
    """One row per gap: what was hit, how often, which layer fixes it, what to do meanwhile, and
    the release that closed it, if this version's list names one after the signal's version."""
    signals = read() if signals is None else signals
    closed = closes() if closed is None else closed
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for e in signals:
        r = rows.setdefault((e["kind"], e["coord"], e.get("source_kind", "")), {
            "kind": e["kind"], "coord": e["coord"], "layer": LAYER[e["kind"]], "runs": 0,
            "first": e.get("at"), "last": e.get("at"), "version": e.get("version"), "where": [], "_at": set()})
        r["_at"].add(e.get("at"))
        r["runs"] = len(r["_at"])                 # a run writes its signals at one time; several places, one run
        r["last"] = max(r["last"] or "", e.get("at") or "")
        r["version"] = max(r["version"] or "0", e.get("version") or "0", key=_v)
        if e.get("where") and e["where"] not in r["where"]:
            r["where"].append(e["where"])
        if e["kind"] == "missing-source":           # ADR-0072 §3: kept here, never exported
            r["source_kind"] = e.get("source_kind", "")
            r["asked"] = r.get("asked", 0) + 1     # each line is a question asked, not a run
            q = r.setdefault("questions", [])
            if e.get("question") and e["question"] not in q:
                q.append(e["question"])
    fixes = _gap_fixes() if any(k[0] == "gap-error" for k in rows) else {}
    for r in rows.values():
        r.pop("_at")
        sub = r["coord"].split(":", 1)[0]
        r["meanwhile"] = (fixes.get(r["coord"][len("error:"):]) if r["kind"] == "gap-error" else None) \
            or MEANWHILE.get(f"{r['kind']}:{sub}") or MEANWHILE[r["kind"]]
        r["closed_in"] = next((v for v in sorted(closed, key=_v)
                               if _v(v) > _v(r["version"] or "0") and r["coord"] in closed[v]), None)
    return sorted(rows.values(), key=lambda r: (r["closed_in"] is not None, r["layer"], -r["runs"], r["coord"]))


def lines(rows: list[dict[str, Any]]) -> list[str]:
    """The report in plain words."""
    if not rows:
        return ["No gaps recorded."]
    out = []
    for r in rows:
        what = {"extends-domain": f"adds to the domain's {r['coord'].split(':', 2)[-1]}",
                "missing-source": f"{r['coord']} from a {r.get('source_kind')} source",
                }.get(r["kind"], r["coord"])
        how = (f"{len(r['where'])} place(s)" if r["kind"] == "extends-domain"
               else f"asked {r['asked']} time(s)" if r["kind"] == "missing-source" else f"{r['runs']} run(s)")
        head = f"[{r['layer']}] {r['kind']}: {what}, {how}"
        if r["closed_in"]:
            out.append(f"{head}. Closed in {r['closed_in']} (you run {version()}): remove your workaround.")
        else:
            out.append(f"{head}. Meanwhile: {r['meanwhile']}.")
    return out


__all__ = ["LAYER", "closes", "compare", "extends_domain", "lines", "report"]
