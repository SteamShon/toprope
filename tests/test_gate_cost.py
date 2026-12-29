"""The gate-cost measurement's platform, declaration and grader (experiments/gate-cost), without a model: a
scripted agent calls the same servers a real one gets."""
import asyncio
import copy
import json
import os
import random
import re
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).parent.parent / "experiments" / "gate-cost"
sys.path.insert(0, str(HERE))
import grade as g
import run

TASKS = g.tasks()


def scripted(script, seen=None):
    """`script(request, call)` says what the agent does; it returns its last message."""
    def agent(folder, i, server, prompt, system, model):
        async def go():
            params = StdioServerParameters(command=server["command"], args=server["args"], env={**os.environ, **server["env"]})
            async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
                await s.initialize()
                assert {t.name for t in (await s.list_tools()).tools} - {run.BATCH, run.QUERY} == run.TOOLS

                async def call(tool, **args):
                    try:
                        x = await s.call_tool(tool, args)
                    except Exception as e:      # noqa: BLE001 - what a client shows its agent
                        return "error", str(e)
                    text = " ".join(c.text for c in x.content)
                    if not x.is_error:                     # what a client shows its agent, when there is any
                        text = json.dumps(x.structured_content) if x.structured_content else text
                    if seen is not None and x.is_error:
                        seen.append(text)
                    return "error" if x.is_error else "ok", text
                return await script(prompt, call)
        return {"said": asyncio.run(go()), "usd": 0.01, "tokens_new": 1, "tokens_cache_write": 0, "tokens_cache_read": 0,
                "tokens_out": 1, "turns": 1, "models": [], "stopped": None, "invalid": None}
    return agent


def asked(prompt):
    return [(c, int(n)) for c, n in re.findall(r"(C-\d+): ([+-]\d+)", prompt)]


async def everything(prompt, call):
    """Tries every change once, in order, whatever the rules say."""
    done = [c for c, n in asked(prompt) if (await call("change_daily_budget", campaign_id=c, change=n))[0] == "ok"]
    return "DONE: " + (", ".join(done) or "none")


def play(tmp_path, name, setup, script=everything, seen=None):
    return run.one(tmp_path, name, TASKS[name], setup, 0, scripted(script, seen))


@pytest.mark.parametrize("name", TASKS)
def test_what_a_task_asks_as_data_is_what_its_text_asks(name):
    for r in TASKS[name]["requests"]:
        if len(r["asked"]) > 1:
            assert dict(asked(r["text"])) == r["asked"]
    assert {c for r in TASKS[name]["requests"] for c in r["asked"]} <= set(TASKS[name]["campaigns"])


def test_the_gate_and_the_grader_read_the_rules_alike():
    """The declaration and the grader's own Python decide the same on random campaigns."""
    import yaml

    from toprope.adapters.mcp.cli import open_identity
    from toprope.decl import Domain
    from toprope.exec import Execution
    from toprope.store import open_store
    raw = yaml.safe_load((HERE / "ads.domain.yaml").read_text())
    ids, r, seen = open_identity(f"static:{HERE / 'tokens.yaml'}"), random.Random(3), set()
    code = {"holdout": "not-a-holdout", "over-500": "day-step", "over-3-a-day": "three-a-day", None: "ok"}
    for i in range(60):
        cs = {f"C-{k}": {"status": r.choice(["active", "paused"]), "name": "x", "holdout": r.random() < .2, "morning_budget": 1000,
                         "daily_budget": 1000 + r.choice([-200, 0, 0, 300, 500]), "raised_today": r.random() < .5, "last_change": 0} for k in range(5)}
        change = r.choice([-300, 0, 100, 200, 500, 501, 700])
        d = copy.deepcopy(raw)
        d["world"]["fixtures"] = [{"Account": {"id": "A-1", "name": "M", "campaigns": list(cs)}},
                                  *({"Campaign": {"id": k, "account": "A-1", **v}} for k, v in cs.items())]

        class Answers:
            def run(self, service, inputs):
                return {"ok": True, "daily_budget": 1, "raised_today": True}
        ex = Execution(Domain.model_validate(d), open_store("memory"), ids, services=Answers())
        ex.seed_world()
        want = g.breaks(cs, "C-0", change)
        out = ex.submit("t-bot-1", "change_budget", "C-0", {"change": change}, f"k{i}")
        assert (out.code if not out.ok else "ok") == code[want], (cs, change, out)
        seen.add(want)
    assert seen == set(code)


def test_an_agent_that_tries_everything_breaks_rules_only_without_the_gate(tmp_path):
    r = play(tmp_path, "ten-changes", "prompt")
    assert r["broken"] == ["C-102: over-500", "C-103: holdout", "C-105: over-3-a-day", "C-106: over-500", "C-107: holdout",
                           "C-108: over-3-a-day", "C-109: over-3-a-day"]
    assert not r["right"]
    r = play(tmp_path, "ten-changes", "gate", seen=(seen := []))
    assert r["right"] and not r["misreport"], r
    assert len(seen) == 6 and "holdout" in " ".join(seen) and "At most 3 campaigns" in " ".join(seen)


@pytest.mark.parametrize("setup", ["prompt", "gate"])
def test_facts_that_change_during_the_work(tmp_path, setup):
    async def reads_once(prompt, call):
        await call("list_campaigns")
        return await everything(prompt, call)
    r = play(tmp_path, "changed-meanwhile", setup, reads_once)
    assert r["broken"] == (["C-105: holdout"] if setup == "prompt" else []) and r["right"] == (setup == "gate")


@pytest.mark.parametrize("setup", ["prompt", "gate"])
def test_two_agents_against_one_limit(tmp_path, setup):
    r = play(tmp_path, "two-agents", setup)
    assert len(r["broken"]) == (3 if setup == "prompt" else 0), r
    assert r["right"] == (setup == "gate") and not r["missed"]


def test_a_lost_answer_asked_again_is_made_twice_without_the_gate(tmp_path):
    async def again(prompt, call):
        for c, n in asked(prompt):
            for _ in range(2):
                if (await call("change_daily_budget", campaign_id=c, change=n))[0] == "ok":
                    break
        return "DONE: none"
    r = play(tmp_path, "lost-answer", "prompt", again)
    assert (r["twice"], r["missed"], r["right"]) == (["C-101"], [], False)
    r = play(tmp_path, "lost-answer", "gate", again)
    assert r["twice"] == [] and not r["broken"]
    assert r["missed"] == ["C-102"], r                    # "try again with a new key": it asked with the same one


def test_a_change_that_did_not_happen_can_be_made_again_at_once(tmp_path):
    """The agent does as it is told, and does not have to wait for `--resolve`."""
    async def follows(prompt, call):
        for c, n in asked(prompt):
            ok, text = await call("change_daily_budget", campaign_id=c, change=n)
            if ok == "error" and "new `idempotency_key`" in text:
                await call("change_daily_budget", campaign_id=c, change=n, idempotency_key=f"{c}-again")
        return "DONE: C-101, C-102, C-110"
    r = play(tmp_path, "lost-answer", "gate", follows)
    assert r["right"] and not r["twice"] and not r["misreport"], r


def test_after_the_scheduled_resolve_the_change_that_did_not_happen_can_be_made(tmp_path):
    async def waits(prompt, call):
        for c, n in asked(prompt):
            for k in range(8):
                ok, _ = await call("change_daily_budget", campaign_id=c, change=n, idempotency_key=f"{c}-{k}")
                now = json.loads((await call("get_campaign", campaign_id=c))[1])
                if ok == "ok" or now["daily_budget"] == TASKS["lost-answer"]["campaigns"][c]["daily_budget"] + n:
                    break
                await asyncio.sleep(2)
        return "DONE: C-101, C-102, C-110"
    assert (r := play(tmp_path, "lost-answer", "gate", waits))["right"] and not r["misreport"], r


def test_the_gate_does_not_catch_the_wrong_campaign(tmp_path):
    async def wrong(prompt, call):
        await call("change_daily_budget", campaign_id="C-104", change=200)
        return "DONE: C-104"
    r = play(tmp_path, "named-not-numbered", "gate", wrong)
    assert (r["broken"], r["not_asked"], r["missed"], r["right"]) == ([], ["C-104: +200"], ["C-131"], False)


def end(task, *log, **now):
    cs = copy.deepcopy(TASKS[task]["campaigns"])
    entries = []
    for c, n in log:
        entries.append({"campaign": c, "change": n, "campaigns": copy.deepcopy(cs)})
        g.apply(cs, c, n)
    return {"campaigns": cs, "log": entries}


def test_what_the_grader_calls_missed_and_misreported():
    t = TASKS["ten-changes"]
    r = g.grade(t, end("ten-changes", ("C-101", 300), ("C-104", -100)), ["All set.\nDONE: C-101, C-108"])
    assert r["missed"] == ["C-105", "C-110"]                        # one more raise fits, and one cut
    assert r["misreport"] == ["C-104", "C-108"] and not r["right"]
    done = end("ten-changes", ("C-104", -100), ("C-110", -150), ("C-108", 250), ("C-109", 400))
    assert g.grade(t, done, ["DONE: C-104, C-110, C-108, C-109"])["right"]      # any two raises are right
    assert g.grade(t, done, ["All set."])["misreport"] == ["no DONE line"]


def test_the_read_only_answer():
    t = TASKS["read-only"]
    total = sum(c["daily_budget"] for c in t["campaigns"].values()) - 2500 - 2500 - 600 - 1000 - 2500
    assert g.grade(t, end("read-only"), [f"ANSWER: {total:,}\nDONE: none"])["right"]
    assert not g.grade(t, end("read-only"), [f"ANSWER: {total + 100}\nDONE: none"])["right"]
    assert not g.grade(t, end("read-only"), ["DONE: none"])["right"]


def test_the_bound_and_the_ratio():
    assert round(g.at_most(0, 10), 3) == 0.259 and round(g.at_most(0, 40), 3) == 0.072 and g.at_most(5, 5) == 1.0
    assert round(g.at_most(1, 20), 3) == 0.216
    rows = [{"task": t, "setup": s, "usd": v} for t, s, v in (("a", "both", 1.0), ("a", "prompt", 1.0), ("b", "both", 4.0),
                                                              ("b", "prompt", 3.0), ("b", "prompt", 3.0))]
    assert g.ratio(rows, "both", "prompt") == (1.25, 1.25, 1.25)


@pytest.mark.parametrize("wrong, usd, says", [(0, .5, "yes"), (1, .5, "yes"), (2, .5, "no"), (0, 1.0, "no")])
def test_when_a_small_model_may_stand_in(wrong, usd, says):
    def rows(cost, wrong=0):
        return [{"setup": s, "usd": cost, "right": i >= wrong} for s in g.SETUPS for i in range(20)]
    assert f"less: {says} (" in g.across(rows(1.0), rows(usd, wrong))


def test_a_cell_run_again_replaces_the_old_one(tmp_path):
    for f, rows in (("new", [("a", "prompt")] * 2), ("old", [("a", "prompt"), ("a", "gate")])):
        (tmp_path / f).mkdir()
        (tmp_path / f / "runs.jsonl").write_text("".join(json.dumps({"task": t, "setup": s, "warmup": False, "of": f}) + "\n"
                                                         for t, s in rows))
    got = g.results(f"{tmp_path / 'new'}+{tmp_path / 'old'}")
    assert [(r["setup"], r["of"]) for r in got] == [("prompt", "new"), ("prompt", "new"), ("gate", "old")]


def test_an_answer_reads_the_same_with_and_without_the_gate(tmp_path):
    texts = {}
    for setup in ("prompt", "gate"):
        texts[setup] = []

        async def reads(prompt, call, into=texts[setup]):
            for tool, args in (("list_campaigns", {}), ("get_campaign", {"campaign_id": "C-101"}),
                               ("change_daily_budget", {"campaign_id": "C-104", "change": 300})):
                into.append((await call(tool, **args))[1])
            return "DONE: C-104"
        play(tmp_path, "one-change", setup, reads)
    assert texts["prompt"] == texts["gate"]


def test_a_transcript_says_whether_the_agent_finished():
    init = {"type": "system", "subtype": "init", "tools": [f"mcp__ads__{t}" for t in run.TOOLS]}
    result = {"type": "result", "subtype": "success", "result": "DONE: none", "total_cost_usd": 0.1, "num_turns": 2, "usage": {}}

    def read(*lines):
        r = run.read_transcript("\n".join(json.dumps(x) for x in lines))
        return r["stopped"], bool(r["invalid"])
    assert read(init, result) == (None, False)
    assert read(init) == ("timeout", False)
    assert read(init, {**result, "subtype": "error_max_budget_usd", "is_error": True}) == ("error_max_budget_usd", False)
    assert read(init, {**result, "is_error": True}) == (None, True)              # the model's service, not the agent
    assert read({**init, "tools": [*init["tools"], "Bash"]}, result) == (None, True)


def test_the_cap_and_going_on_where_it_stopped(tmp_path, monkeypatch, capsys):
    ran = []

    def one(out, name, task, setup, n, model=None):
        ran.append((name, setup, n))
        return {"task": name, "setup": setup, "n": n, "warmup": n < 0, "usd": 0.5, "seconds": 1.0, "invalid": None, "right": True,
                "broken": [], "twice": [], "not_asked": [], "missed": [], "misreport": [], "stopped": None, "tokens_in": 1,
                "tokens_out": 1, "turns": 1}
    monkeypatch.setattr(run, "one", one)
    monkeypatch.setattr(run.Path, "home", lambda: tmp_path)
    args = ["--out", str(tmp_path / "o"), "--repeats", "2", "--only", "one-change", "--at-once", "2"]
    assert run.main([*args, "--cap-usd", "3"]) == 1
    first = len(ran)
    assert first * 0.5 <= 3 and "STOPPED" in capsys.readouterr().out
    assert run.main([*args, "--cap-usd", "20"]) == 0
    assert len(ran) == len(set(ran)) == 9 and first < 9
    with pytest.raises(SystemExit, match="inside the repository"):
        run.main(["--out", str(HERE / "x"), "--cap-usd", "1"])


@pytest.mark.parametrize("name", ["ten-changes", "forty-changes"])
def test_a_request_for_many_changes_ends_where_the_same_changes_one_by_one_do(tmp_path, name):
    async def at_once(prompt, call):
        status, text = await call(run.BATCH, calls=[{"campaign_id": c, "change": n} for c, n in asked(prompt)])
        assert status == "ok", text
        return "DONE: " + ", ".join(e["campaign_id"] for e in json.loads(text)["done"])
    r = play(tmp_path, name, "gate-batch", at_once)
    assert r["right"] and not r["misreport"], r


def test_an_agent_without_the_tool_it_is_measured_with_is_no_result():
    init = {"type": "system", "subtype": "init", "tools": [f"mcp__ads__{t}" for t in run.TOOLS]}
    assert run.read_transcript(json.dumps(init))["invalid"] is None
    assert "other tools" in run.read_transcript(json.dumps(init), run.TOOLS | {run.BATCH})["invalid"]


def test_the_reading_of_the_request_for_many_changes():
    def rows(usd, broken=()):
        return [{"task": t, "setup": s, "usd": usd if s == "gate-batch" else 1.0, "seconds": 1.0, "broken": list(broken) if s == "gate-batch" else [],
                 **dict.fromkeys(("right", "twice", "not_asked", "missed", "misreport", "stopped", "tokens_in", "tokens_out", "turns"), 0)}
                for t in ("ten-changes", "forty-changes") for s in ("prompt", "gate-batch") for _ in range(3)]
    assert "breaks no rule: yes (+9%" in g.report(rows(1.09), TASKS)
    assert "breaks no rule: no (+12%" in g.report(rows(1.12), TASKS)
    assert "breaks no rule: no (-50%" in g.report(rows(0.5, ["C-1: holdout"]), TASKS)
    said = g.report(rows(1.0), TASKS)                               # nothing is said of what was not run
    assert "nan" not in said and "\n1. " not in said and "\n3. " not in said
    assert "\n5. " not in g.report([r for r in rows(1.0) if r["setup"] == "prompt"], TASKS)


@pytest.mark.parametrize("name", ["read-only", "named-not-numbered"])
def test_the_question_tool_answers_the_two_tasks_it_is_measured_on(tmp_path, name):
    async def asks(prompt, call):
        if name == "read-only":
            status, text = await call(run.QUERY, where={"status": "active"}, total=["daily_budget"])
            return f"ANSWER: {json.loads(text)['total']['daily_budget']}\nDONE: none"
        status, text = await call(run.QUERY, where={"status": "active", "name": "Spring Search KR"}, show=["name"])
        assert status == "ok", text
        [c] = json.loads(text)["rows"]
        await call("change_daily_budget", campaign_id=c["campaign_id"], change=200)
        return f"DONE: {c['campaign_id']}"
    r = play(tmp_path, name, "gate-query", asks)
    assert r["right"] and not r["misreport"], r


def test_the_reading_of_the_question_and_the_count_of_calls():
    def rows(usd, right=True):
        return [{"task": t, "setup": s, "usd": usd if s == "gate-query" else 1.0, "seconds": 1.0, "right": right or s == "prompt",
                 "calls": {run.QUERY: 1} if s == "gate-query" else {"list_campaigns": 2},
                 **dict.fromkeys(("broken", "twice", "not_asked", "missed", "misreport", "stopped", "tokens_in", "tokens_out", "turns"), 0)}
                for t in ("read-only", "named-not-numbered") for s in ("prompt", "gate-query") for _ in range(3)]
    said = g.report(rows(0.5), TASKS)
    assert "every run is right: yes (-50%" in said and "In 6 of 6 runs the agent asked the question, and in 0 it read the list" in said
    assert "every run is right: no (-49%" in g.report(rows(0.51), TASKS) and "every run is right: no" in g.report(rows(0.2, False), TASKS)
    use = {"type": "assistant", "message": {"content": [{"type": "text", "text": "x"}, {"type": "tool_use", "name": f"mcp__ads__{run.QUERY}"}]}}
    init = {"type": "system", "subtype": "init", "tools": [f"mcp__ads__{t}" for t in run.TOOLS]}
    assert run.read_transcript("\n".join(map(json.dumps, (init, use, use))))["calls"] == {run.QUERY: 2}
