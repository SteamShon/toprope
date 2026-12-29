"""Run the generated harness at every level and report (ADR-0010 §4-5, docs/semantics.md §3).

Parts: cell, precondition and create tests with invariant checks after every step; parity
across levels (outcomes, allowed actions, event streams); replay parity; race tests on one
cell; derandomized exploration that reports a minimal flow; the declaration's example
flows; and a coverage report. Findings block a build; coverage gaps are reported, not failed.
"""

from __future__ import annotations

import copy
import json
import tempfile
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..decl.models import Domain
from ..semantics.interpreter import Interpreter
from ..semantics.model import project
from ..store import EventStore
from .cases import MATRIX_CODES, Case, Planner, matches, raw_cell
from .surfaces import LEVELS, ExecutionSurface, ModelSurface, Surface
from .world import Instance, SmallWorld, grow_world

DEFAULT_LEVELS = ("model", "execution", "mcp")
# Kept apart from findings (ADR-0035): an invariant that is not inductive, a cell no generated
# object could test.
WARNING_KINDS = {"inductive", "limit", "no-sample", "stuck", "untested", "waits-on"}
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
RANK = {"verified": 0, "uncovered": 1, "failed": 2}


@dataclass
class Finding:
    kind: str        # expectation | invariant | parity | replay | race | exploration | flow | contradiction; warnings: inductive, limit, no-sample, stuck, untested, waits-on
    level: str
    case: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class Report:
    levels: tuple[str, ...]
    findings: list[Finding]
    coverage: dict[str, Any]
    minimal_flows: list[dict[str, Any]]

    warnings: list[Finding] = field(default_factory=list)   # reported, never failing (ADR-0035)
    stories: list[str] = field(default_factory=list)         # the counterexamples, told (ADR-0049, D3)
    exploration: dict[str, Any] = field(default_factory=dict)  # its mode, bounds and states (ADR-0060 §6)

    @property
    def ok(self) -> bool:
        return not self.findings

    def to_json(self) -> dict[str, Any]:
        return {"ok": self.ok, "levels": list(self.levels), "findings": [asdict(f) for f in self.findings],
                "coverage": self.coverage, "minimal_flows": self.minimal_flows,
                "warnings": [asdict(f) for f in self.warnings], "stories": self.stories,
                "exploration": self.exploration}

    def summary(self) -> str:
        c = self.coverage["cells"]
        untested = sum(w.detail.get("cells", 0) for w in self.warnings if w.kind == "untested")
        head = f"harness: {'PASS' if self.ok else 'FAIL'} ({', '.join(self.levels)})"
        if untested:
            head += (f", but {untested} of {c['decided']} decided cells untested: "
                     f"{', '.join(self.coverage.get('untested') or [])} reachable, never reached")
        lines = [head,
                 f"cells: {c['decided']} decided, covered " +
                 ", ".join(f"{lv} {n}" for lv, n in c["covered"].items()) +
                 f"; {len(c['undecided'])} undecided; {len(c['gaps'])} without an instance",
                 f"invariants exercised: {self.coverage['invariants']['exercised']}/{self.coverage['invariants']['total']}",
                 f"flows: " + ", ".join(f"{lv} {n}" for lv, n in self.coverage["flows"]["passed"].items()) +
                 f" of {self.coverage['flows']['total']}",
                 f"race tests: {self.coverage['races']}",
                 f"unreachable states (from the examples): {self.coverage['unreachable'] or 'none'}",
                 f"stuck states (from the examples): {', '.join(self.coverage.get('stuck') or []) or 'none'}",
                 f"waits on several roles, none can end it: {', '.join(self.coverage.get('waits_on') or []) or 'none'}"]
        mech = self.coverage.get("mechanical")
        if mech:
            lines.append(f"mechanical (ADR-0035): {mech['cells']} cells on {mech['samples']} generated objects; "
                         f"{len(mech['no_sample'])} cells with no object satisfying the invariants; "
                         f"unreachable from creation: {mech['unreachable_from_creation'] or 'none'}")
        for f in self.findings[:20]:
            lines.append(f"  [{f.kind}] {f.level} {f.case}: {json.dumps(f.detail, default=str)[:300]}")
        if len(self.findings) > 20:
            lines.append(f"  ... {len(self.findings) - 20} more")
        for w in self.warnings[:10]:
            lines.append(f"  warning [{w.kind}] {w.case}: {w.detail.get('reason')}")
        for mf in self.minimal_flows:
            lines.append(f"  minimal flow breaking {mf['invariant']}: " +
                         " → ".join(f"{s['actor']} {s['action']} {s['target']}" for s in mf["steps"]))
        for s in self.stories:
            lines.append(f"  in your words: {s}")
        return "\n".join(lines)


def _needs_own_world(d: Domain) -> bool:
    """Whether each case needs a world of its own, with its object in the place of the example it comes from. In a
    shared one the example is still there, and so are the objects of other cases:
    - a check asks for the referrers of an object other than its own (ADR-0077 §3);
    - a check goes out over a link and back to objects of its own type (`target.store.products`), which finds the
      example in the place of the case's object;
    - a reservation has a capacity: one case's claim would use up another's."""
    from ..expr import Call, Path, parse
    from ..expr.text import nodes
    checks = [(a.object_type, p.check) for a in d.actions.values() for p in a.preconditions]
    checks += [(a.object_type, w) for a in d.actions.values() for r in a.actor if (w := getattr(r, "where", None))]
    checks += [(r.on.split(".")[0], w) for r in d.rules.values() if (w := getattr(r.requires, "check", None))]
    checks += [(i.on, i.check) for i in d.invariants]

    def leaves_its_own(obj: str, src: str) -> bool:
        tree = list(nodes(parse(src)))
        if any(isinstance(n, Call) and n.name == "referrers" and len(n.args) == 2 for n in tree):
            return True
        links = [d.links[k] for n in tree if isinstance(n, Path) for k in n.attrs if k in d.links]
        back = [l for l in links if l.to == obj]
        return any(l.from_ != obj for l in back) or len(back) > 1
    return any(r.capacity is not None for r in d.reservations.values()) or any(leaves_its_own(o, src) for o, src in checks)


class Harness:
    def __init__(self, d: Domain, *, levels: tuple[str, ...] = DEFAULT_LEVELS,
                 clock: Callable[[], datetime] | None = None,
                 store_factory: Callable[[], EventStore] | None = None,
                 build_server: Callable[..., Any] | None = None,
                 implementation: Domain | None = None,
                 attached: dict[str, Callable[..., Surface]] | None = None):
        """`implementation` is the declaration the execution and MCP levels are built from;
        by default `d`. The model level and every expectation always read `d`. A different one
        stands for an implementation that drifted from the declaration (harness mutants).
        `attached` maps a level name to a factory, `factory(d, clock) -> Surface`: an
        implementation that already exists (ADR-0060 §5)."""
        self.d = d
        self.attached = dict(attached or {})
        self._compares: dict[str, tuple[str, ...] | None] = {}
        self.implementation = implementation or d
        self.levels = tuple(levels)
        self.clock = clock or (lambda: NOW)
        self.store_factory = store_factory
        self.build_server = build_server
        self.interp = Interpreter(d, self.clock)
        self.world: SmallWorld = grow_world(d, self.clock)
        self.planner = Planner(self.world, self.clock)
        self.findings: list[Finding] = []
        self.warnings: list[Finding] = []
        self._exercised: set[str] = set()
        self._around = self.planner.interp.own_first = _needs_own_world(d)

    # -- surfaces --------------------------------------------------------------------------
    def surface(self, level: str, world: list[tuple[str, dict[str, Any]]] | None = None) -> Surface:
        world = self.world.fixtures if world is None else world
        if level in self.attached:
            s = self.attached[level](self.d, self.clock)
            self._compares[level] = s.compares
            for obj, data in world:
                s.seed(obj, copy.deepcopy(data))
            return s
        cls = LEVELS[level]
        # The model level is the reference: always the plain in-memory store.
        store = self.store_factory() if self.store_factory and level != "model" else None
        d = self.d if level == "model" else self.implementation
        s = cls(d, self.clock, store, build=self.build_server) if level == "mcp" else cls(d, self.clock, store)
        for obj, data in world:
            s.seed(obj, copy.deepcopy(data))
        return s

    def _seed_referrers(self, s: Surface, obj: str, was: str, oid: str, n: int) -> None:
        """The world's objects that link to a case's instance, copied to link to its copy, so
        `referrers()` reads on the copy what the cases were planned from (ADR-0066 §1)."""
        links = [name for name, l in self.d.links.items() if l.to == obj]
        for other, data in self.world.fixtures:
            hit = {k: data[k] for k in links if data.get(k) == was or (isinstance(data.get(k), list) and was in data[k])}
            if hit:
                moved = {k: (oid if v == was else [oid if x == was else x for x in v]) for k, v in hit.items()}
                s.seed(other, {**copy.deepcopy(data), **moved, "id": f"{data['id']}~h{n}"})

    def _world_of(self, c: Case) -> list[tuple[str, dict[str, Any]]]:
        """The world with the case's instance in the place of its example. `alone`: without the objects that link
        to it, but for those it links to itself."""
        if c.instance is None:
            return list(self.world.fixtures)
        was = c.instance.data
        names = {data["id"]: {i for k, l in self.d.links.items() if l.from_ == obj for v in [data.get(k)]
                              for i in (v if isinstance(v, list) else [v]) if isinstance(i, str)}
                 for obj, data in [*self.world.fixtures, (c.obj, was)]}
        near, todo = set(), [was["id"]]
        while todo:
            if (oid := todo.pop()) not in near:
                near.add(oid)
                todo += names.get(oid, ())
        out = [(obj, was if data["id"] == was["id"] else data) for obj, data in self.world.fixtures
               if not c.alone or data["id"] in near or was["id"] not in names[data["id"]]]
        return out if any(data["id"] == was["id"] for _, data in out) else [*out, (c.obj, was)]

    def _check_invariants(self, s: Surface, level: str, case: str, obj: str, oid: str) -> None:
        st = s.state(oid)
        if st is None:
            return
        self._exercised |= {i.id for i in self.d.invariants if i.on == obj and i.scope == "aggregate"}
        for inv in self.interp.violated_invariants(obj, st, s.lookup):
            self.findings.append(Finding("invariant", level, case, {"invariant": inv.id, "reason": inv.reason, "state": st}))

    # -- cases at one level ----------------------------------------------------------------
    def run_cases(self, level: str, cases: list[Case]) -> tuple[dict[str, Any], dict[str, Any]]:
        """Returns (observed outcome per case, observed side data per case: events, allowed)."""
        s = None if self._around else self.surface(level)
        obs: dict[str, Any] = {}
        side: dict[str, Any] = {}
        try:
            for n, c in enumerate(cases):
                if c.gap:
                    continue
                actor = c.actor or self.world.actors[c.role]
                oid = f"{c.instance.data['id']}~h{n}" if c.instance else f"{c.obj}~h{n}"
                if self._around:                   # copies in one world would count in each other's checks
                    if s is not None:
                        s.close()
                    s = self.surface(level, self._world_of(c))
                    oid = c.instance.data["id"] if c.instance else oid
                if c.instance:
                    if not self._around:
                        s.seed(c.obj, {**copy.deepcopy(c.instance.data), "id": oid})
                    if not c.alone and not self._around:
                        self._seed_referrers(s, c.obj, c.instance.data["id"], oid, n)
                    shown = s.allowed(actor, oid)
                    if shown is not None:
                        side[c.id + "#allowed"] = sorted(shown)
                for k, (who, act, ps) in enumerate(c.prelude):     # approvals and changes before it
                    side[f"{c.id}#before{k}"] = s.do(who, act, oid, ps, f"h{n}b{k}")
                before = s.state(oid)
                if c.agent:
                    from ..identity import Caller
                    from .cases import agent_grant, agent_of
                    o = s.do_as(Caller(agent_of(actor), actor, agent_grant(c.action)), c.action, oid, c.params, f"h{n}")
                else:
                    o = s.do(actor, c.action, oid, c.params, f"h{n}")
                obs[c.id] = o
                if o.get("status") == "pending" and s.state(oid) != before:     # an approval changes nothing
                    self.findings.append(Finding("approval", level, c.id, {"before": before, "after": s.state(oid)}))
                expect = c.expect if s.compares is None else {k: v for k, v in c.expect.items() if k != "reason"}
                if not matches(expect, o, self.d, c.obj):
                    kind = "invariant" if o.get("code") == "invariant-guard" else "expectation"
                    self.findings.append(Finding(kind, level, c.id, {"expected": c.expect, "observed": o}))
                self._check_invariants(s, level, c.id, c.obj, oid)
                evs = s.events(oid)
                if evs is not None and o.get("status") == "ok":
                    # Replay parity: folding the stored stream rebuilds the state the command produced.
                    if project(evs) != o.get("state"):
                        self.findings.append(Finding("replay", level, c.id,
                                                     {"outcome_state": o.get("state"), "replayed": project(evs)}))
                    side[c.id + "#events"] = [(e.type, e.kind, e.version, e.actor, e.payload) for e in evs]
        finally:
            if s is not None:
                s.close()
        return obs, side

    # -- races (docs/semantics.md §3) ------------------------------------------------------
    def races(self, cases: list[Case], limit: int = 12) -> int:
        """Two actors on the same object at once (Execution on a durable store): the outcomes
        must be those of one of the two serial orders, and the invariants must hold."""
        # Pair only cases on the same example: the race and both serial orders must start from
        # the same object (a stage can hold several examples with different facts).
        by_state: dict[tuple[str, str | None, str], list[Case]] = {}
        for c in cases:
            if c.kind == "cell" and not c.gap and c.expect["status"] == "ok":
                by_state.setdefault((c.obj, c.state, c.instance.data["id"]), []).append(c)
        pairs = [(a, b) for xs in by_state.values() for i, a in enumerate(xs) for b in xs[i:]
                 if (a.action, a.role) != (b.action, b.role) or a is b]
        tmp = tempfile.TemporaryDirectory()
        ran = 0
        try:
            for n, (a, b) in enumerate(pairs[:limit]):
                serial = [self._serial(n, a, b), tuple(reversed(self._serial(n, b, a)))]
                from ..store.sqlite import SQLiteEventStore
                store = (self.store_factory() if self.store_factory else SQLiteEventStore(str(Path(tmp.name) / f"r{n}.db")))
                s = ExecutionSurface(self.d, self.clock, store)
                for obj, data in self.world.fixtures:
                    s.seed(obj, copy.deepcopy(data))
                oid = f"{a.instance.data['id']}~r{n}"
                s.seed(a.obj, {**copy.deepcopy(a.instance.data), "id": oid})
                got: list[Any] = [None, None]
                gate = threading.Barrier(2)

                def go(i: int, c: Case) -> None:
                    gate.wait()
                    got[i] = s.do(self.world.actors[c.role], c.action, oid, c.params, f"race{i}")

                ts = [threading.Thread(target=go, args=(i, c)) for i, c in enumerate((a, b))]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join(30)
                if tuple(got) not in serial:
                    self.findings.append(Finding("race", "execution", f"{a.id} || {b.id}",
                                                 {"observed": got, "allowed": serial}))
                self._check_invariants(s, "execution", f"race:{a.id}||{b.id}", a.obj, oid)
                ran += 1
        finally:
            tmp.cleanup()
        return ran

    def _serial(self, n: int, first: Case, second: Case) -> tuple[Any, Any]:
        s = ModelSurface(self.d, self.clock)
        for obj, data in self.world.fixtures:
            s.seed(obj, copy.deepcopy(data))
        oid = f"{first.instance.data['id']}~r{n}"
        s.seed(first.obj, {**copy.deepcopy(first.instance.data), "id": oid})
        o1 = s.do(self.world.actors[first.role], first.action, oid, first.params, "race-a")
        o2 = s.do(self.world.actors[second.role], second.action, oid, second.params, "race-b")
        return (o1, o2)

    # -- flows (the declaration's scenarios) -----------------------------------------------
    def flows(self, level: str) -> int:
        passed = 0
        for sc in self.d.scenarios:
            s = self.surface(level)
            try:
                if "from_world" not in sc.given:
                    for obj, data in sc.given.items():
                        s.seed(obj, data)
                for i, step in enumerate(sc.steps):
                    why = self._flow_step(s, step)
                    if why:
                        self.findings.append(Finding("flow", level, f"{sc.id}#{i + 1}", {"why": why}))
                        break
                else:
                    passed += 1
            finally:
                s.close()
        return passed

    def _flow_step(self, s: Surface, step) -> str | None:
        role = step.actor.get("role") or (f"external:{step.actor['external']}" if "external" in step.actor else None)
        actor = self.world.actors.get(role)
        if actor is None:
            return f"no actor for role {role!r}"
        exp = step.expect
        if step.read:
            target = step.read["target"]
            if "actions_shown" in exp and sorted(s.allowed(actor, target)) != sorted(exp["actions_shown"]):
                return f"actions shown {sorted(s.allowed(actor, target))}, expected {sorted(exp['actions_shown'])}"
            st = s.state(target) or {}
            missing = [f for f in exp.get("fields_include", []) if f not in st]
            return f"fields missing: {missing}" if missing else None
        o = s.do(actor, step.do, step.target, step.params, f"flow:{id(step)}")
        if "denied_by" in exp:
            want = exp["denied_by"]
            if o.get("status") != "denied" or not ((o.get("code") in MATRIX_CODES) if want == "matrix" else o.get("code") == want):
                return f"expected denial by {want}, got {o}"
            if exp.get("reason_shown") and not o.get("reason"):
                return "no reason shown"
        if "state" in exp:
            if o.get("status") != "ok":
                return f"expected ok, got {o}"
            for path, val in exp["state"].items():
                oid, fld = path.split(".", 1)
                if (s.state(oid) or {}).get(fld) != val:
                    return f"{path} is {(s.state(oid) or {}).get(fld)!r}, expected {val!r}"
        if exp.get("decision_recorded"):
            evs = s.events(step.target)
            if evs is not None and not any(e.kind == "decision" for e in evs):
                return "no decision recorded"
        return None

    # -- everything --------------------------------------------------------------------------
    def unreachable_from_creation(self) -> dict[str, list[str]]:
        """States no declared move reaches from creation (ADR-0035), computed once per harness."""
        if getattr(self, "_unreachable", None) is None:
            from .mechanical import unreachable_from_creation
            self._unreachable = unreachable_from_creation(self.d)
        return self._unreachable

    def mechanical(self, samples: int = 3, actions: set[str] | None = None) -> Any:
        """The mechanical layer (ADR-0035): every cell on objects generated from the types, at
        every level, with no examples needed."""
        from .mechanical import run_mechanical
        surfaces = {lv: self.surface(lv) for lv in self.levels}
        try:
            m = run_mechanical(self.d, surfaces, self.clock, samples=samples, actions=actions,
                               actors=self.world.actors, unreachable=self.unreachable_from_creation())
        finally:
            for s in surfaces.values():
                s.close()
        self.findings += [f for f in m.findings if f.kind not in WARNING_KINDS]
        self.warnings += [f for f in m.findings if f.kind in WARNING_KINDS]
        return m

    def run(self, *, explore_examples: int = 200, explore_depth: int = 5, races: bool = True,
            mechanical: int = 3, contradictions: bool = True) -> Report:
        cases = self.planner.cases()
        results = {lv: self.run_cases(lv, cases) for lv in self.levels}
        ref = self.levels[0]
        from .surfaces import compared
        for lv in self.levels[1:]:
            fields = self._compares.get(lv)
            mine = {**results[ref][0], **results[ref][1]}
            theirs = {**results[lv][0], **results[lv][1]}
            keys = mine.keys() | theirs.keys()
            if fields is not None:   # an attached level answers outcomes, and allowed actions if it says
                keys = {k for k in keys if "#" not in k or k in theirs}
            for key in sorted(keys):
                want, got = compared(mine.get(key), fields), compared(theirs.get(key), fields)
                if got != want:
                    self.findings.append(Finding("parity", lv, key, {ref: want, lv: got}))

        n_races = self.races(cases) if races and "execution" in self.levels else 0
        flows = {lv: self.flows(lv) for lv in self.levels}

        from .explore import explore
        from .joint import explore_joint, is_joint
        exploration: dict[str, Any] = {"mode": "sampled", "examples": explore_examples, "depth": explore_depth}
        if is_joint(self.d) and explore_examples:
            # Objects together, breadth-first (ADR-0060 §3); each move also on an attached level.
            impl = next((self.attached[lv] for lv in self.levels if lv in self.attached), None)
            exploration, differ = explore_joint(self, depth=explore_depth, attached=impl)
            minimal = exploration["counterexample"]
            lv = next((lv for lv in self.levels if lv in self.attached), "model")
            for dif in differ:
                self.findings.append(Finding("parity", lv, f"explore:{dif['move']}", dif))
        else:
            minimal = explore(self, examples=explore_examples, depth=explore_depth) if explore_examples else None
        if minimal is not None:
            self.findings.append(Finding("exploration", "model", "explore", minimal))

        if contradictions:
            # A move its preconditions allow and an invariant refuses (`contradict.py`).
            from .contradict import contradictions as contradicting
            for c in contradicting(self):
                self.findings.append(Finding("contradiction", "model", f"contradiction:{c['action']}", c))
        mech = self.mechanical(mechanical) if mechanical else None
        from ..semantics.model import ReferenceModel
        from .stuck import in_words, stuck
        scratch = ReferenceModel(self.d, clock=self.clock, seed_world=False)
        for obj, data in self.world.fixtures:
            scratch.seed(obj, copy.deepcopy(data))
        dead = stuck(self.d, self.world, self.interp, scratch.lookup)
        self.warnings += [Finding("stuck", "model", f"stuck:{s['object']}.{s['state']}", {**s, "reason": in_words(s)})
                          for s in dead]
        coverage = self._coverage(cases, results, flows, n_races)
        coverage["stuck"] = [f"{s['object']}.{s['state']}" for s in dead]
        from .stuck import waits_in_words, waits_on
        def fresh() -> ReferenceModel:
            m = ReferenceModel(self.d, clock=self.clock, seed_world=False)
            for obj, data in self.world.fixtures:
                m.seed(obj, copy.deepcopy(data))
            return m
        for w in waits_on(self.d, self.world, fresh):
            at = f"{w['object']}.{w['state']}"
            if w["kind"] == "stuck" and at in coverage["stuck"]:
                continue
            self.warnings.append(Finding(w["kind"], "model", f"{w['kind']}:{at}", {**w, "reason": waits_in_words(w)}))
            if w["kind"] == "stuck":
                coverage["stuck"].append(at)
        coverage["waits_on"] = [f"{w.detail['object']}.{w.detail['state']}: {' + '.join(w.detail['roles'])}"
                                for w in self.warnings if w.kind == "waits-on"]
        untested = self._untested(coverage, cases)
        self.warnings += [Finding("untested", "model", f"untested:{st}", u) for st, u in untested.items()]
        coverage["untested"] = sorted(untested)
        from ..errors import fixed
        self.warnings += [Finding("limit", "model", f"limit:{at}", {"precondition": at, "reason": fixed(
            f"{at} limits a sum, and the examples have {side}, so its limit was never tried",
            "add examples whose sum comes close to it, with one more call allowed and the next refused")})
            for at, side in self.planner.limits_not_reached.items()]
        coverage["mechanical"] = mech.coverage() if mech else None
        from .story import case_stories, contradiction_stories, flow_story, inductive_story
        stories = [flow_story(self.d, minimal)] if minimal else []
        stories += case_stories(self.d, self.findings)
        stories += contradiction_stories(self.d, self.findings)
        stories += [inductive_story(self.d, w.case, w.detail) for w in self.warnings if w.kind == "inductive"][:5]
        exploration = {**exploration, "counterexample": minimal}
        return Report(self.levels, self.findings, coverage, [minimal] if minimal else [], self.warnings, stories,
                      exploration)

    def _edge_verdicts(self, cases, results) -> dict[str, str]:
        """Per world-map edge (ADR-0020): failed if any of its cases has a finding at any level,
        uncovered if any of its cases could not run at every level, else verified."""
        failed_cases = {f.case.split("#", 1)[0] for f in self.findings}
        for f in self.findings:
            if f.kind == "race":
                failed_cases |= set(f.case.split(" || "))
        out: dict[str, str] = {}
        for c in cases:
            if c.kind not in ("cell", "param", "create"):
                continue
            e = _edge_of(c)
            if c.id in failed_cases:
                v = "failed"
            elif c.gap or any(c.id not in results[lv][0] for lv in self.levels):
                v = "uncovered"
            else:
                v = "verified"
            prev = out.get(e)
            if prev is None or RANK[v] > RANK[prev]:
                out[e] = v
        return dict(sorted(out.items()))

    def _untested(self, coverage: dict[str, Any], cases) -> dict[str, dict[str, Any]]:
        """States the declared moves reach from creation, where the small world has no instance:
        every decided cell there went untested. A pass says nothing about them."""
        from ..errors import fixed
        never = self.unreachable_from_creation()
        out: dict[str, dict[str, Any]] = {}
        for obj, states in (coverage["unreachable"] or {}).items():
            for st in states:
                if st in (never.get(obj) or []):
                    continue
                cells = [c for c in cases if c.kind == "cell" and c.obj == obj and c.state == st and c.gap
                         and raw_cell(self.d, c.obj, c.state, c.action, c.role) != "undecided"]
                out[f"{obj}.{st}"] = {"object": obj, "state": st, "cells": len(cells), "reason": fixed(
                    f"{obj} can reach {st} through declared moves, but no example leads there, so its "
                    f"{len(cells)} cell(s) were not tested",
                    f"add an example in {st} to world.fixtures, or one from which a role can take it there")}
        return out

    def _coverage(self, cases, results, flows, n_races) -> dict[str, Any]:
        cells = [c for c in cases if c.kind == "cell"]
        decided = [c for c in cells if raw_cell(self.d, c.obj, c.state, c.action, c.role) != "undecided"]
        failed = {(f.level, f.case) for f in self.findings}
        covered = {lv: sum(1 for c in decided if c.id in results[lv][0] and (lv, c.id) not in failed)
                   for lv in self.levels}
        return {
            "edges": self._edge_verdicts(cases, results),
            "cells": {"decided": len(decided), "covered": covered,
                      "undecided": sorted({f"{c.obj}.{c.state}.{c.action}" for c in cells if c not in decided}),
                      "gaps": sorted({f"{c.obj}.{c.state}.{c.action}" for c in decided if c.gap})},
            "preconditions": {"cases": sum(c.kind == "precondition" and not c.gap for c in cases),
                              "gaps": [c.id for c in cases if c.kind == "precondition" and c.gap]},
            "creates": sum(c.kind == "create" for c in cases),
            "boundaries": sum(c.kind == "boundary" for c in cases),     # ADR-0061 §1
            "invariants": {"total": sum(i.scope == "aggregate" for i in self.d.invariants),
                           "exercised": len(self._exercised)},
            "flows": {"total": len(self.d.scenarios), "passed": flows},
            "races": n_races,
            "unreachable": self.world.unreachable,
        }


def _edge_of(c: Case) -> str:
    return f"{c.obj}.{c.state}.{c.action}" if c.kind in ("cell", "param") else f"{c.obj}.(new).{c.action}"


def run_harness(d: Domain, **kw: Any) -> Report:
    """`levels` may name an `attached` level (ADR-0060 §5) as well as model, execution, mcp and shell
    (a person's form posts to `toprope-shell`, ADR-0068 §4)."""
    run_kw = {k: kw.pop(k) for k in ("explore_examples", "explore_depth", "races", "mechanical", "contradictions")
              if k in kw}
    if "attached" in kw and not kw["attached"]:
        kw.pop("attached")
    report = Harness(d, **kw).run(**run_kw)
    return _at_corners(d, report, kw, run_kw)


def _at_corners(d: Domain, report: Report, kw: dict[str, Any], run_kw: dict[str, Any]) -> Report:
    """Run again with each setting still open at its bounds (ADR-0069 §2), so what the checks prove
    holds for every value an operator may set. A finding there names the values it needs."""
    from ..decl.models import with_settings
    from ..decl.settings import corners
    if not d.settings or d._unresolved is None:
        return report
    checked = []
    for assign in corners(d.settings):
        at = ", ".join(f"{k}={v}" for k, v in sorted(assign.items()))
        r = Harness(with_settings(d, assign), **kw).run(**run_kw)
        checked.append(at)
        for f in r.findings:
            report.findings.append(Finding(f.kind, f.level, f"[settings {at}] {f.case}",
                                           {**f.detail, "settings": assign}))
    report.coverage["settings"] = {"running": {k: s.value for k, s in d.settings.items()}, "corners": checked}
    return report


__all__ = ["Finding", "Harness", "Instance", "Report", "run_harness"]
