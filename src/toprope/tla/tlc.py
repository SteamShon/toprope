"""Run TLC on a declaration's model level and judge the result (ADR-0043). Used by the `tla`
job (`tools/tla_check.py`) and by the change check when a TLC jar is configured."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from ..decl import Domain
from ..errors import fixed
from . import BOUND, export, write

OK, VIOLATION = 0, 12          # TLC's exit statuses: no error; a safety (invariant) violation
PASSING = ("checked", "violation: known")   # a known break: the harness already fails on it


def reads(d: Domain, obj: str, src: str) -> set[str]:
    """The object types an expression on `obj` reads: `obj`, the objects its links lead to
    (through `target.<link>...`, or from an item a quantifier binds), and those that point at one
    (`referrers('<link>')`)."""
    from ..decl.validate import _item_type
    from ..expr import Call, ParseError, Path as Ref, parse
    from ..expr.eval import bound_name
    from ..expr.text import parts
    out = {obj}
    try:
        node = parse(src)
    except ParseError:
        return out

    def walk(n: Any, scope: dict[str, str | None]) -> None:
        if isinstance(n, Ref):
            here = scope.get(n.root)                  # None: plain data, which leads to no object
            for attr in n.attrs:
                link = d.links.get(attr)
                if here is None or link is None or link.from_ != here:
                    break
                here = link.to
                out.add(here)
            return
        if isinstance(n, Call) and (b := bound_name(n)) is not None:
            item = _item_type(d, n.args[0], obj, scope)
            walk(n.args[0], scope)
            for k in n.args[2:]:
                walk(k, {**scope, b: item})
            return
        for k in parts(n):
            walk(k, scope)
    walk(node, {"target": obj})
    for name in re.findall(r"""referrers\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]""", src):
        if name in d.links:
            out.add(d.links[name].from_)
    return out


def partial(d: Domain, e: Any) -> dict[str, list[str]]:
    """The invariants the model checks only in part: each, with the elements the export left out
    that write an object it reads (an action, or an operation, reaction or timer through its
    actions), or the invariant itself when the export left it out. TLC's "checked" says nothing
    about the flows those elements take, so it is not a pass (ADR-0043)."""
    writes: dict[str, set[str]] = {}
    for el in e.left_out:
        kind, _, name = el.partition(" ")
        if el in d.actions:
            writes[el] = {d.actions[el].object_type}
        elif kind == "operation" and name in d.operations:
            writes[el] = {d.actions[s.do].object_type for s in d.operations[name].steps if s.do in d.actions}
        elif kind == "reaction" and name in d.reactions and d.reactions[name].do in d.actions:
            writes[el] = {d.actions[d.reactions[name].do].object_type}
        elif kind == "timer" and name in d.timers and d.timers[name].do in d.actions:
            writes[el] = {d.actions[d.timers[name].do].object_type}
    out: dict[str, list[str]] = {}
    for inv in d.invariants:
        if f"invariant {inv.id}" in e.left_out:
            out[inv.id] = [f"invariant {inv.id}"]
            continue
        hit = sorted(el for el, objs in writes.items() if objs & reads(d, inv.on, inv.check))
        if hit:
            out[inv.id] = hit
    return out


def never_taken(e: Any, tlc_output: str) -> list[str]:
    """The declaration's elements none of whose step operators TLC ever took, from its coverage
    report (`-coverage`): an action, a reaction or timer, or an operation's start or step. A model
    that never takes a move checks nothing about it, so a "checked" that hides one is not a pass.
    A resumed run is not counted: a run need not stop."""
    taken: dict[str, int] = {}
    for name, total in re.findall(r"^<(\w+) line [^>]*>: \d+:(\d+)\s*$", tlc_output, re.MULTILINE):
        taken[name] = int(total)              # the last report wins: TLC prints one at the end
    if not taken:
        return []
    by: dict[str, list[str]] = {}
    for op, el in e.origin.items():
        if not el.endswith("a resumed run"):
            by.setdefault(el, []).append(op)
    return sorted(el for el, ops in by.items() if all(taken.get(op, 0) == 0 for op in ops))


def model_check(d: Domain, jar: Path, out: Path, stem: str) -> dict[str, Any]:
    """Export `d`, run TLC on it with one worker in `out/stem`, and replay a violation on the
    interpreter. `verdict` is TLC's; `judged` adds the replay's (see PASSING)."""
    from . import Unsupported
    try:
        e = export(d)
    except Unsupported as x:           # a value of the world the model cannot hold: not checked
        if x.gap is not None:
            from ..gaps import record as gap_signal
            gap_signal("gap-error", f"tla:{x.gap}", str(x))
        verdict = fixed(f"not checked: the model cannot hold {x}",
                        "give the world's objects values TLC can hold (whole numbers for numbers), "
                        "or run the harness without --tlc")
        return {"module": None, "dir": stem, "replay": None, "verdict": verdict, "judged": verdict,
                "distinct_states": None, "broken": [], "steps": 0, "left_out": {}, "partial": {},
                "never_taken": [], "trace": None, "gap": x.gap}
    dirp = Path(out) / stem
    write(e, dirp)
    trace = dirp / f"{e.name}.trace.json"
    cmd = ["java", "-XX:+UseParallelGC", "-cp", str(jar), "tlc2.TLC", "-workers", "1", "-coverage", "60", "-metadir",
           str(dirp / "states"), "-dumpTrace", "json", str(trace), "-config", f"{e.name}.cfg", f"{e.name}.tla"]
    r = subprocess.run(cmd, cwd=dirp, capture_output=True, text=True, check=False)
    (dirp / "tlc.out").write_text(r.stdout + r.stderr)
    m = re.findall(r"(\d+) distinct states found", r.stdout)
    distinct = int(m[-1]) if m else None
    broken = re.findall(r"Invariant (\S+) is violated", r.stdout)
    verdict = ("checked" if r.returncode == OK else "violation" if r.returncode == VIOLATION
               else f"error (exit {r.returncode})")
    if distinct is not None and distinct >= BOUND - 1:
        verdict = "not checked: the state bound was reached"
    replay = None
    if r.returncode == VIOLATION:
        from .replay import harness_broken, judge, parse_trace
        inv, steps = parse_trace(r.stdout)
        replay = judge(d, inv, steps, harness_broken(d))
    idle = never_taken(e, r.stdout) if verdict == "checked" else []
    if idle:            # a move no reachable state allows: the check says nothing about it
        verdict = "checked, but never took " + "; ".join(idle) + ": no state the model reaches allows it"
    partly = partial(d, e) if verdict == "checked" else {}
    if partly:          # left-out moves could change what an invariant reads: not a pass
        verdict = "checked in part: " + "; ".join(f"{inv} can change through {', '.join(els)}, which the model leaves out"
                                                  for inv, els in sorted(partly.items()))
    judged = verdict if replay is None else \
        f"violation: {replay['verdict']}" + (f" ({replay['why']})" if replay.get("why") else "")
    return {"module": e.name, "dir": stem, "replay": replay, "verdict": verdict, "judged": judged,
            "distinct_states": distinct, "broken": broken, "steps": len(e.steps), "left_out": e.left_out,
            "partial": partly, "never_taken": idle,
            "trace": str(trace) if trace.exists() else None}
