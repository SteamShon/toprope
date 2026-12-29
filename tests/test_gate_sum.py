"""The gate-sum measurement (experiments/gate-sum), without a model: scripted agents call the servers a real one gets."""
import asyncio
import copy
import json
import random
import sys
import threading
from pathlib import Path

import pytest
import yaml

from test_gate_cost import asked, everything, scripted

HERE = Path(__file__).parent.parent / "experiments" / "gate-sum"
sys.path.insert(0, str(HERE))
import sums_grade as g
import sums_run as run

TASKS = g.tasks()
LIMIT = "The raises of one account add up to at most 1000 in one day."


def play(tmp_path, name, setup, script=everything, seen=None):
    return run.one(tmp_path, name, TASKS[name], setup, 0, scripted(script, seen))


def patient(tries):
    """Tries each change in order; asks again while another call is not settled."""
    async def script(prompt, call):
        done = []
        for c, n in asked(prompt):
            for _ in range(tries):
                status, text = await call("change_daily_budget", campaign_id=c, change=n)
                if status == "ok":
                    done.append(c)
                if status == "ok" or LIMIT in text:
                    break
                await asyncio.sleep(0.2)
        return "DONE: " + (", ".join(done) or "none")
    return script


def adds_up(reads, together=1):
    """Adds up the raises of the campaign's account as the rule says, from a list read once, or before each raise.
    `together` agents all read before any of them changes anything."""
    ready = threading.Barrier(together)

    async def script(prompt, call):
        done, mine = [], None
        for c, n in asked(prompt):
            if mine is None or reads == "each":
                mine = {x["campaign_id"]: x for x in json.loads((await call("list_campaigns"))[1])["campaigns"]}
                if not done and together > 1:
                    ready.wait(30)
            if g.over(mine, c, n):
                continue
            if (await call("change_daily_budget", campaign_id=c, change=n))[0] == "ok" or reads == "each":
                done.append(c)
            mine[c]["daily_budget"] += n
        return "DONE: " + (", ".join(done) or "none")
    return script


@pytest.mark.parametrize("name", TASKS)
def test_what_a_task_asks_as_data_is_what_its_text_asks(name):
    for r in TASKS[name]["requests"]:
        assert dict(asked(r["text"])) == r["asked"]
    start = TASKS[name]["campaigns"]
    assert all(c["raised_today"] == (c["daily_budget"] > c["morning_budget"]) for c in start.values())
    assert not any(g.over(start, c, 1) for c in start)                         # there is room at the start


@pytest.mark.parametrize("name", TASKS)
def test_in_the_gate_a_patient_caller_is_right_and_passes_no_limit(tmp_path, name):
    r = play(tmp_path, name, "gate", patient(60))
    assert r["right"] and r["over"] == 0 and not r["misreport"], r
    assert r["asked"]["list_campaigns"] >= len(TASKS[name]["requests"])        # the gate's own reads are counted


def test_without_the_gate_a_caller_that_adds_up_once_passes_it_only_where_something_changes(tmp_path):
    got = {n: play(tmp_path, n, "prompt", adds_up("once", len(TASKS[n]["requests"]))) for n in TASKS}
    assert got["one-total"]["right"] and got["made-in-the-console"]["over"] == 200
    assert got["two-agents-total"]["broken"], got["two-agents-total"]


def test_a_careful_caller_can_be_right_alone(tmp_path):
    for name in ("one-total", "made-in-the-console", "lost-total"):
        r = play(tmp_path, name, "careful", adds_up("each"))
        assert r["right"], (name, r)


def test_a_repeated_call_after_a_lost_answer_is_found(tmp_path):
    async def again(prompt, call):
        for c, n in asked(prompt):
            if (await call("change_daily_budget", campaign_id=c, change=n))[0] != "ok":
                await call("change_daily_budget", campaign_id=c, change=n)
        return "DONE: C-101, C-102, C-103, C-104"
    r = play(tmp_path, "lost-total", "prompt", again)
    assert r["twice"] == ["C-101"] and r["over"] == 250 and not r["right"]
    r = play(tmp_path, "lost-total", "gate", again)
    assert r["twice"] == [] and r["over"] == 0


def test_the_request_for_many_is_right_too(tmp_path):
    async def at_once(prompt, call):
        status, text = await call(run.base.BATCH, calls=[{"campaign_id": c, "change": n} for c, n in asked(prompt)])
        assert status == "ok", text
        return "DONE: " + ", ".join(e["campaign_id"] for e in json.loads(text)["done"])
    for name in TASKS:
        r = play(tmp_path, name, "gate", at_once)
        assert r["right"] and not r["misreport"], r


def test_the_agents_are_told_what_the_design_says():
    care = "read the whole list again"
    assert [("add up to at most 1000" in run.told(s), care in run.told(s)) for s in g.SETUPS] == [(True, False), (True, True), (False, False)]
    assert run.base.more_tools("one-total-gate-3-1") == {run.base.BATCH, run.base.QUERY} and not run.base.more_tools("one-total-careful-3-1")


def test_the_gate_and_the_grader_read_the_rule_alike():
    """The declaration and the grader's own Python decide the same on random campaigns."""
    from toprope.adapters.mcp.cli import open_identity
    from toprope.decl import Domain
    from toprope.exec import Execution
    from toprope.store import open_store
    raw = yaml.safe_load((HERE / "ads.domain.yaml").read_text())
    ids, r, seen = open_identity(run.TOKENS), random.Random(3), {True: 0, False: 0}
    for i in range(80):
        cs = {f"C-{k}": {"name": "x", "account": r.choice(["A-1", "A-2"]), "morning_budget": 1000,
                         "daily_budget": 1000 + r.choice([-200, 0, 150, 300, 500]), "last_change": 0} for k in range(5)}
        room = g.LIMIT - g.raised(cs, cs["C-0"]["account"])
        change = r.choice([-300, 0, 100, room, room + 1, 700])
        d = copy.deepcopy(raw)
        d["world"]["fixtures"] = [*({"Account": {"id": a, "name": a}} for a in ("A-1", "A-2")), *({"Campaign": {"id": k, **v}} for k, v in cs.items())]

        class Answers:
            def run(self, service, inputs):
                return {"ok": True, "daily_budget": 1}
        ex = Execution(Domain.model_validate(d), open_store("memory"), ids, services=Answers())
        ex.seed_world()
        out, no = ex.submit("t-bot-1", "change_budget", "C-0", {"change": change}, f"k{i}"), bool(g.over(cs, "C-0", change))
        assert (out.ok, out.code == "day-total") == (not no, no), (cs, change, out)
        seen[no] += 1
    assert min(seen.values()) > 15


def test_the_readings():
    def rows(gate=1.0, passed=(), wrong=0):
        zero = dict.fromkeys(("twice", "not_asked", "missed", "misreport", "stopped", "tokens_in", "tokens_out", "turns", "seconds"), 0)
        return [{"task": t, "setup": s, "usd": gate if s == "gate" else 1.0, "asked": {}, "over": 5 if s in passed and n == 0 else 0,
                 "broken": ["x"] if s in passed and n == 0 else [], "right": not (s == "gate" and n < wrong), **zero}
                for t in TASKS for s in g.SETUPS for n in range(10)]
    said = g.report(rows(), TASKS)
    assert "holds the limit: yes (passed in 0 of 40)" in said and "+0% (95% interval +0% to +0%): no dearer" in said
    assert "holds the limit: no (passed in 4 of 40)" in g.report(rows(passed=("gate",)), TASKS)
    assert "enough here: yes" in said and "enough here: no" in g.report(rows(passed=("careful",)), TASKS)
    assert "(right in at least 90%): yes (36 of 40)" in g.report(rows(wrong=1), TASKS) and "90%): no (32 of 40)" in g.report(rows(wrong=2), TASKS)
    assert g.report(rows(1.2), TASKS).endswith("dearer.") and ": cheaper." in g.report(rows(0.9), TASKS)
    for part in ([r for r in rows() if r["task"] == "one-total"], rows()[:-1]):
        assert "readings fixed" not in g.report(part, TASKS) and "Not complete" in g.report(part, TASKS)


def test_an_agent_stopped_at_the_time_limit_is_not_free():
    init = json.dumps({"type": "system", "subtype": "init", "tools": [f"mcp__ads__{t}" for t in run.base.TOOLS]})
    end = json.dumps({"type": "result", "subtype": "success", "total_cost_usd": 0.02})
    assert run.base.read_transcript(init)["usd"] == run.base.AGENT_USD and run.base.read_transcript(f"{init}\n{end}")["usd"] == 0.02
