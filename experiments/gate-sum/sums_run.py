"""Runs the gate-sum measurement (docs/experiments/gate-sum-design.md): four tasks, three setups, several times.

    uv run python experiments/gate-sum/sums_run.py --out ~/gate-sum/small --repeats 10 --cap-usd 3.5 --model <small>
    uv run python experiments/gate-sum/sums_run.py --out ~/gate-sum/large --repeats 10 --cap-usd <14 less what the small one spent> --model <large>

It is gate-cost's runner and platform (`../gate-cost/run.py` says how it works) with this measurement's tasks, rule and grader."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "gate-cost")]
import sums_grade  # noqa: E402

_spec = importlib.util.spec_from_file_location("gate_sum_base", HERE.parent / "gate-cost" / "run.py")
base = importlib.util.module_from_spec(_spec)                    # a copy of its own: gate-cost's keeps its setups
_spec.loader.exec_module(base)
TOKENS = f"static:{HERE.parent / 'gate-cost' / 'tokens.yaml'}"


def told(setup: str) -> str:
    texts = {"gate": (), "prompt": ("rules.md",), "careful": ("rules.md", "careful.md")}[setup]
    return "\n\n".join([base.ROLE, *((HERE / t).read_text().strip() for t in texts)])


def prepare(folder: Path, task: dict[str, Any], setup: str) -> list[dict[str, Any]]:
    """Writes the platform's state, and the gate's store if there is one. Returns one MCP server per agent."""
    folder.mkdir(parents=True)
    state = folder / "state.json"
    state.write_text(json.dumps({"campaigns": task["campaigns"], "log": [], "lose": task.get("lose", {}), "asked": {},
                                 "after_first_change": task.get("after_first_change", {})}))
    env = {"GATE_COST_STATE": str(state)}
    if setup != "gate":
        return [{"command": base.SERVER[0], "args": base.SERVER[1:], "env": env} for _ in task["requests"]]
    from toprope.adapters.mcp.cli import open_identity
    from toprope.decl import load_domain
    from toprope.exec import Execution
    from toprope.proxy import confirm_binding
    from toprope.store import open_store
    d = yaml.safe_load((HERE / "ads.domain.yaml").read_text())
    d["world"]["fixtures"] = [*({"Account": {"id": a, "name": a}} for a in sorted({c["account"] for c in task["campaigns"].values()})),
                              *({"Campaign": {"id": k, **{f: v for f, v in c.items() if f != "raised_today"}}} for k, c in task["campaigns"].items())]
    (folder / "ads.domain.yaml").write_text(yaml.safe_dump(d, sort_keys=False))
    (folder / "binding.yaml").write_text(yaml.safe_dump({
        "upstream": {"command": base.SERVER, "pass_env": ["GATE_COST_STATE"]},
        "tools": {"change_daily_budget": {
                      "action": "change_budget", "target": "campaign_id", "load": "get_campaign", "batch": True,
                      "result": {"daily_budget": "integer"},
                      "read_back": {"tool": "get_campaign", "done": "answer.last_change == params.change", "settle_after": "2s"}},
                  "get_campaign": {"read": True}, "list_campaigns": {"read": True}},
        "sync": {"Campaign": {"list": "list_campaigns", "id": "campaign_id", "items": "campaigns", "page": "page", "pages": "pages",
                              "query": True, "before_sums": True}}}))
    ids = open_identity(TOKENS)
    confirm_binding(folder / "binding.yaml", ids.resolve("t-dana"))
    store = f"sqlite:{folder / 'gate.db'}"
    Execution(load_domain(folder / "ads.domain.yaml"), open_store(store), ids).seed_world()
    args = ["--domain", str(folder / "ads.domain.yaml"), "--binding", str(folder / "binding.yaml"), "--store", store, "--no-seed",
            "--identity", TOKENS, "--audit", str(folder / "audit.jsonl")]
    return [{"command": base.PROXY[0], "args": args, "env": {**env, "TOPROPE_TOKEN": f"t-bot-{i + 1}"}} for i in range(len(task["requests"]))]


base.told, base.prepare = told, prepare
base.more_tools = lambda folder: {base.BATCH, base.QUERY} if "-gate-" in folder else set()
base.resolves = lambda setup, task: False                         # the binding reads a call back by itself
base.tasks, base.grade, base.report = sums_grade.tasks, sums_grade.grade, sums_grade.report
base.SETUPS, base.BATCHED, base.ASKING = sums_grade.SETUPS, (), ()
base.AGENT_USD = 0.5                                              # for one agent; the runs under way hold back this much of the cap each
_read = base.read_transcript


def read_transcript(*args: Any) -> dict[str, Any]:
    """An agent stopped at the time limit never says what it cost: it counts as the most it may cost, not as free."""
    got = _read(*args)
    return {**got, "usd": base.AGENT_USD} if got["stopped"] == "timeout" else got


base.read_transcript = read_transcript
main, one = base.main, base.one

if __name__ == "__main__":
    raise SystemExit(main())
