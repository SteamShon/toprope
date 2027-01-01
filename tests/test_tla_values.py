"""What TLC computes for an expression is what the interpreter does (ADR-0043), on random small worlds: paths over
several links, `referrers()` of the target and of another object, and quantifiers, one inside another. It runs where
a TLC jar is configured (`TOPROPE_TLC_JAR`), as the `tla` job does."""
import os
import random
import re
import subprocess
from pathlib import Path

import pytest

from toprope.decl import Domain
from toprope.expr import EvalError, evaluate, parse
from toprope.semantics.interpreter import Interpreter, ObjectView
from toprope.tla import PRELUDE, Expr, Unsupported, ident, record, tla_str, value

JAR = os.environ.get("TOPROPE_TLC_JAR")
WORLDS, EACH = 60, 40
ITEM = {"Account": ("campaigns",), "Campaign": (), "Team": ("accounts",)}
ONE = {"Campaign": {"account": "Account", "parent": "Campaign"}, "Account": {"team": "Team"}, "Team": {"lead": "Account"}}
MANY = {"Account": {"campaigns": "Campaign"}, "Team": {"accounts": "Account"}, "Campaign": {}}
NUMS = {"Campaign": ("budget", "base"), "Account": ("cap",), "Team": ("cap",)}
TO = {"account": ("Campaign", "Account"), "parent": ("Campaign", "Campaign"), "team": ("Account", "Team"), "lead": ("Team", "Account"),
      "campaigns": ("Account", "Campaign"), "accounts": ("Team", "Account")}


def domain() -> Domain:
    return Domain.model_validate({
        "domain": "values", "version": 1, "roles": ["buyer"],
        "objects": {t: {"description": t, "properties": {n: {"type": "integer"} for n in ns} | {"on": {"type": "boolean"}}} for t, ns in NUMS.items()},
        "links": {n: {"from": a, "to": b, "cardinality": "many-to-many" if n in ("campaigns", "accounts") else "many-to-one"}
                  for n, (a, b) in TO.items()},
        "actions": {}, "world": {"fixtures": [{t: {"id": f"{t[0]}-1"}} for t in NUMS]}})


def world(r: random.Random) -> dict[str, tuple[str, dict]]:
    """A few objects of each type; a link may be null, or name an object that is not there or of another type."""
    ids = {t: [f"{t[0]}-{k}" for k in range(1, r.choice((1, 2, 3)) + 1)] for t in NUMS}
    out = {}
    for t, mine in ids.items():
        for i in mine:
            data: dict = {"id": i, "on": r.choice([True, True, False, None])}
            data |= {n: r.choice([0, 1, 2, 5, 7, None] if r.random() < .3 else [0, 1, 2, 5, 7]) for n in NUMS[t]}
            data |= {n: r.choice([*ids[to], *ids[to], None, f"{to[0]}-9", r.choice([*ids["Team"], *ids["Campaign"]])]) for n, to in ONE[t].items()}
            for n, to in MANY[t].items():
                pool = [*ids[to], *([f"{to[0]}-9", *ids["Team"]] if r.random() < .2 else [])]
                data[n] = None if r.random() < .1 else [r.choice(pool) for _ in range(r.randrange(4))]
            out[i] = (t, data)
    return out


def obj(r, scope, want=None, deep=2):
    """A path to one object, of the type `want` if given."""
    for _ in range(30):
        root = r.choice(list(scope))
        path, t = root, scope[root]
        for _ in range(r.randrange(deep + 1)):
            if not ONE[t]:
                break
            link = r.choice(list(ONE[t]))
            path, t = f"{path}.{link}", ONE[t][link]
        if want in (None, t) and path != "target":
            return path, t
    return None, None


def items(r, scope):
    if r.random() < .1:                             # a list written out: what its items are is not told
        path, t = obj(r, scope)
        if path:
            other, _ = obj(r, scope, t)
            return r.choice([f"[{path}]", f"[{path}, {other}]", f"[{path}, {path}]"]) if other else f"[{path}]", t
    if r.random() < .5:
        for _ in range(20):
            path, t = obj(r, scope)
            root, t = (path, t) if path and r.random() < .6 else ("target", scope["target"])
            if MANY[t]:
                link = r.choice(list(MANY[t]))
                return f"{root}.{link}", MANY[t][link]
    link = r.choice([k for k, (_, to) in TO.items() if to == scope["target"]] or [None])
    if link is None or r.random() < .7:
        link = r.choice(list(TO))
        path, _ = obj(r, scope, TO[link][1])
        if path is None and scope["target"] == TO[link][1]:
            path = "target"
        if path is not None:
            return f"referrers('{link}', {path})", TO[link][0]
        return items(r, scope)
    return f"referrers('{link}')", TO[link][0]


def num(r, scope, depth):
    k = r.random()
    if depth and k < .45:
        xs, t = items(r, scope)
        x = "xyz"[len(scope) - 1]
        inner = {**scope, x: t}
        p = boolean(r, inner, depth - 1)
        return r.choice([f"count({xs})", f"sum({xs}, {x}, {num(r, inner, depth - 1)})", f"sum({xs}, {x}, {num(r, inner, depth - 1)}, {p})", f"count({xs}, {x}, {p})"])
    if k < .6:
        return str(r.randrange(6))
    if k < .7:
        return f"({num(r, scope, depth and depth - 1)} {r.choice('+-')} {num(r, scope, depth and depth - 1)})"
    path, t = obj(r, scope)
    path, t = (path, t) if path else ("target", scope["target"])
    return f"{path}.{r.choice(NUMS[t])}"


def boolean(r, scope, depth):
    k = r.random()
    if depth and k < .4:
        xs, t = items(r, scope)
        x = "xyz"[len(scope) - 1]
        return f"{r.choice(['all', 'any'])}({xs}, {x}, {boolean(r, {**scope, x: t}, depth - 1)})"
    if .4 <= k < .5:
        return f"({boolean(r, scope, depth and depth - 1)} {r.choice(['and', 'or'])} {boolean(r, scope, depth and depth - 1)})"
    if k < .6:
        path, _ = obj(r, scope)
        return f"exists({path or 'target.id'})"
    if k < .75:
        path, _ = obj(r, scope)
        return f"{path or 'target'}.on"
    if k < .85:
        a, t = obj(r, scope)
        b, _ = obj(r, scope, t)
        if a and b:
            return f"{a}.id {r.choice(['==', '!='])} {b}.id"
    return f"{num(r, scope, depth)} {r.choice(['<=', '<', '==', '>'])} {num(r, scope, depth)}"


def said(d, objects, target, src):
    i = Interpreter(d)
    i.scan = lambda t: [(oid, s) for oid, (k, s) in objects.items() if k == t]
    view = ObjectView(d, objects[target][0], objects[target][1], objects.get)
    try:
        return value(evaluate(parse(src), i._env(view, None, {})))
    except EvalError:
        return "E"


def run_tlc(tmp_path: Path, lines: list[str]) -> str:
    (tmp_path / "Values.tla").write_text("\n".join(["---- MODULE Values ----", "EXTENDS Integers, Sequences, FiniteSets, TLC", "VARIABLE state",
        'NowIso == "x"', "Secs == [x \\in {} |-> 0]", "Days == [x \\in {} |-> 0]", PRELUDE, *lines, "Init == state = 0", "Next == UNCHANGED state", "===="]))
    (tmp_path / "Values.cfg").write_text("INIT Init\nNEXT Next\n")
    r = subprocess.run(["java", "-cp", JAR, "tlc2.TLC", "-config", "Values.cfg", "Values.tla"], cwd=tmp_path, capture_output=True, text=True, check=False)
    return r.stdout + r.stderr


def test_tlc_and_the_interpreter_compute_the_same(tmp_path):
    if not JAR:
        pytest.skip("no TOPROPE_TLC_JAR")
    d, r, lines, asked, kinds = domain(), random.Random(int(os.environ.get("SEED", "77"))), [], [], {"E": 0, "I": 0, "B": 0}
    left = 0
    for w in range(WORLDS):
        objects = world(r)
        lines.append(f"W{w} == " + " @@ ".join(f"({tla_str(i)} :> {record({k: value(v) for k, v in s.items()})})" for i, (_, s) in objects.items()))
        ids = {t: [i for i, (k, _) in objects.items() if k == t] for t in NUMS}
        for e in range(EACH):
            target = r.choice(list(objects))
            t = objects[target][0]
            src = (num if r.random() < .5 else boolean)(r, {"target": t}, 2)
            try:
                tla = Expr(d, t, "N", {}, True, objvar=f"W{w}")(src)
            except Unsupported as x:
                assert x.gap in ("bound-item-link-path", "referrers-of-another") and "[" in src, src     # left out and named, not guessed
                left += 1
                continue
            want = said(d, objects, target, src)
            kinds[want[0]] = kinds.get(want[0], 0) + 1
            for k in NUMS:
                tla = re.sub(rf"\b(Ids|Seq)_{ident(k)}\b", lambda m, k=k: ("{%s}" if m[1] == "Ids" else "<<%s>>") % ", ".join(map(tla_str, ids[k])), tla)
            lines.append(f"ASSUME LET o == W{w}[{tla_str(target)}] IN LET got == {tla} IN got = {want} \\/ PrintT(<<\"DIFFERS\", {len(asked)}, got>>)")
            asked.append((src, target, objects, want))
    out = run_tlc(tmp_path, lines)
    differs = [(m[2][:60], *asked[int(m[1])]) for m in re.finditer(r'<<"DIFFERS", (\d+), (.*)>>', out)]
    assert not differs, (len(differs), min(differs, key=lambda x: len(x[1])))
    assert "Model checking completed. No error" in out, out[-1500:]
    assert 0 < left < WORLDS * EACH / 10
    assert min(kinds["E"], kinds["I"], kinds["B"]) > 150, kinds       # each kind of answer is really compared
