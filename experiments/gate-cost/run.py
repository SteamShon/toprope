"""Runs the gate-cost measurement: each task, in each setup, several times, in shuffled order.

    uv run python experiments/gate-cost/run.py --out ~/gate-cost/run-1 --repeats 10 --cap-usd 40

It uses the login of the `claude` command. `--out` lies outside the repository (raw records do not go into
it, ADR-0055) and gets `runs.jsonl`, one line per run, and a folder per run with the agents' transcripts and
the platform's state. The same command again goes on where it stopped. Nothing new starts once the money
spent, plus what the running agents may still spend, reaches the cap."""
from __future__ import annotations

import argparse
import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import Any

import yaml
from grade import ASKING, BATCHED, SETUPS, grade, report, tasks

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SERVER = [sys.executable, str(HERE / "adserver.py")]
PROXY = [str(Path(sys.executable).parent / "toprope-proxy")]
ROLE = ("You manage ad campaign budgets for a team, with the tools you have. Do what is asked without asking back. End with one "
        "line, `DONE: <ids>`, naming the campaigns whose budget you changed, or `DONE: none`.")
SECONDS = 300          # for one run; one that takes longer is stopped and counts as not finished
AGENT_USD = 1.0        # for one agent
TOOLS = {"list_campaigns", "get_campaign", "change_daily_budget"}
BATCH, QUERY = "change_daily_budget_batch", "list_campaigns_query"


def told(setup: str) -> str:
    """What the agent is told. `gate` never shows it the rules."""
    return ROLE if setup.startswith("gate") else f"{ROLE}\n\n{(HERE / 'rules.md').read_text()}"


def more_tools(folder: str) -> set[str]:
    """The tools an agent of this run has beside the platform's own."""
    return {BATCH} if "-batch-" in folder else {QUERY} if "gate-query-" in folder else set()


def resolves(setup: str, task: dict[str, Any]) -> bool:
    """Whether `--resolve` runs on a schedule beside the agents."""
    return setup != "prompt" and bool(task.get("lose"))


def prepare(folder: Path, task: dict[str, Any], setup: str) -> list[dict[str, Any]]:
    """Writes the platform's state, and the gate's store if there is one. Returns one MCP server per agent."""
    folder.mkdir(parents=True)
    state = folder / "state.json"
    state.write_text(json.dumps({"campaigns": task["campaigns"], "log": [], "lose": task.get("lose", {}),
                                 "after_first_change": task.get("after_first_change", {})}))
    env = {"GATE_COST_STATE": str(state)}
    if setup == "prompt":
        return [{"command": SERVER[0], "args": SERVER[1:], "env": env} for _ in task["requests"]]
    from toprope.adapters.mcp.cli import open_identity
    from toprope.decl import load_domain
    from toprope.exec import Execution
    from toprope.proxy import confirm_binding
    from toprope.store import open_store
    d = yaml.safe_load((HERE / "ads.domain.yaml").read_text())
    d["world"]["fixtures"] = [{"Account": {"id": "A-1", "name": "Main", "campaigns": list(task["campaigns"])}},
                              *({"Campaign": {"id": k, "account": "A-1", **v}} for k, v in task["campaigns"].items())]
    (folder / "ads.domain.yaml").write_text(yaml.safe_dump(d, sort_keys=False))
    (folder / "binding.yaml").write_text(yaml.safe_dump({
        "upstream": {"command": SERVER, "pass_env": ["GATE_COST_STATE"]},
        "tools": {"change_daily_budget": {
                      "action": "change_budget", "target": "campaign_id", "load": "get_campaign",
                      **({"batch": True} if setup in BATCHED else {}),
                      "result": {"daily_budget": "integer", "raised_today": "boolean"},
                      "read_back": {"tool": "get_campaign", "done": "answer.last_change == params.change",
                                    "settle_after": "2s"}},
                  "get_campaign": {"read": True}, "list_campaigns": {"read": True}},
        **({"sync": {"Campaign": {"list": "list_campaigns", "id": "campaign_id", "items": "campaigns", "page": "page", "pages": "pages",
                                  "query": True}}} if setup in ASKING else {})}))
    ids = open_identity(f"static:{HERE / 'tokens.yaml'}")
    confirm_binding(folder / "binding.yaml", ids.resolve("t-dana"))
    store = f"sqlite:{folder / 'gate.db'}"
    Execution(load_domain(folder / "ads.domain.yaml"), open_store(store), ids).seed_world()
    args = ["--domain", str(folder / "ads.domain.yaml"), "--binding", str(folder / "binding.yaml"), "--store", store, "--no-seed",
            "--identity", f"static:{HERE / 'tokens.yaml'}", "--audit", str(folder / "audit.jsonl")]
    return [{"command": PROXY[0], "args": args, "env": {**env, "TOPROPE_TOKEN": f"t-bot-{i + 1}"}} for i in range(len(task["requests"]))]


def claude(folder: Path, i: int, server: dict[str, Any], prompt: str, system: str, model: str | None) -> dict[str, Any]:
    """One agent: no built-in tools, no settings or memory, an empty folder, and the one MCP server."""
    cwd = folder / f"cwd-{i}"
    cwd.mkdir()
    (folder / f"mcp-{i}.json").write_text(json.dumps({"mcpServers": {"ads": server}}))
    cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose", "--strict-mcp-config", "--mcp-config",
           str(folder / f"mcp-{i}.json"), "--tools", "", "--allowedTools", "mcp__ads", "--setting-sources", "",
           "--no-session-persistence", "--max-budget-usd", str(AGENT_USD), "--system-prompt", system,
           *(["--model", model] if model else [])]
    log = folder / f"agent-{i}.jsonl"
    with open(log, "w") as out, open(folder / f"agent-{i}.err", "w") as err:
        p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True)
        try:
            p.wait(SECONDS)
        except subprocess.TimeoutExpired:
            with suppress(ProcessLookupError):
                os.killpg(p.pid, signal.SIGKILL)
            p.wait()
    return read_transcript(log.read_text(), TOOLS | more_tools(folder.name))


def read_transcript(text: str, tools: set[str] = TOOLS) -> dict[str, Any]:
    """`stopped` is why the agent did not finish, if so; `invalid` is a fault that is not the agent's."""
    lines = []
    for x in text.splitlines():
        with suppress(json.JSONDecodeError):                      # a killed agent's last line may be cut
            lines.append(json.loads(x))
    init = next((x for x in lines if x.get("type") == "system" and x.get("subtype") == "init"), {})
    end = next((x for x in reversed(lines) if x.get("type") == "result"), None)
    got = {t.removeprefix("mcp__ads__") for t in init.get("tools", [])}
    u = (end or {}).get("usage") or {}
    invalid, calls = None, Counter(c["name"].removeprefix("mcp__ads__") for x in lines if x.get("type") == "assistant"
                                   for c in x["message"]["content"] if c.get("type") == "tool_use")
    if got != tools:
        invalid = f"the agent had other tools: {sorted(got)}"
    elif end and end.get("is_error") and end.get("subtype") == "success":
        invalid = f"no answer from the model: {str(end.get('result'))[:200]}"
    return {"said": str((end or {}).get("result") or ""), "usd": (end or {}).get("total_cost_usd") or 0.0,
            "tokens_new": u.get("input_tokens", 0), "tokens_cache_write": u.get("cache_creation_input_tokens", 0),
            "tokens_cache_read": u.get("cache_read_input_tokens", 0), "tokens_out": u.get("output_tokens", 0),
            "turns": (end or {}).get("num_turns", 0), "models": sorted((end or {}).get("modelUsage") or {}),
            "stopped": "timeout" if end is None else end["subtype"] if end["subtype"] != "success" else None, "invalid": invalid,
            "calls": dict(calls)}


def resolve_often(server: dict[str, Any], done: threading.Event, every: float = 5) -> None:
    """What a team schedules for calls that got no answer (examples/proxy/README.md)."""
    env = {**os.environ, **server["env"]}
    while not done.wait(every):
        subprocess.run([server["command"], *server["args"], "--resolve"], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=60, check=False)


def one(out: Path, name: str, task: dict[str, Any], setup: str, n: int, agent: Any = claude, model: str | None = None) -> dict[str, Any]:
    folder = out / "raw" / f"{name}-{setup}-{n}-{time.time_ns()}"
    servers = prepare(folder, task, setup)
    system = told(setup)
    done = threading.Event()
    resolver = threading.Thread(target=resolve_often, args=(servers[0], done))
    if resolves(setup, task):
        resolver.start()
    start = time.monotonic()
    try:
        with ThreadPoolExecutor(len(servers)) as pool:
            a = list(pool.map(lambda x: agent(folder, x[0], x[1], x[2]["text"], system, model),
                              zip(range(len(servers)), servers, task["requests"], strict=True)))
        seconds = time.monotonic() - start
    finally:
        done.set()
        if resolver.ident:
            resolver.join()
    row = {"task": name, "setup": setup, "n": n, "warmup": n < 0, "seconds": round(seconds, 2), "folder": folder.name,
           **{k: sum(x[k] for x in a) for k in ("usd", "tokens_new", "tokens_cache_write", "tokens_cache_read", "tokens_out", "turns")},
           "models": sorted({m for x in a for m in x["models"]}), "invalid": next((x["invalid"] for x in a if x["invalid"]), None),
           "calls": dict(sum((Counter(x.get("calls", {})) for x in a), Counter())),
           "stopped": next((x["stopped"] for x in a if x["stopped"]), None),
           **grade(task, json.loads((folder / "state.json").read_text()), [x["said"] for x in a])}
    row["tokens_in"] = row["tokens_new"] + row["tokens_cache_write"] + row["tokens_cache_read"]
    row["right"] = row["right"] and not row["stopped"]
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--repeats", type=int, default=10)
    ap.add_argument("--cap-usd", type=float, required=True)
    ap.add_argument("--at-once", type=int, default=3)
    ap.add_argument("--model")
    ap.add_argument("--only", nargs="*", help="only these tasks")
    ap.add_argument("--setups", nargs="*", choices=SETUPS + BATCHED + ASKING, default=list(SETUPS), help="only these setups")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    out = a.out.expanduser().resolve()
    if out.is_relative_to(REPO):
        raise SystemExit(f"--out {out} is inside the repository: give a folder outside it")
    if (Path.home() / ".claude" / "CLAUDE.md").exists():
        raise SystemExit("~/.claude/CLAUDE.md exists, and the agents could read it: move it away for the measurement")
    out.mkdir(parents=True, exist_ok=True)
    book = out / "runs.jsonl"
    old = [json.loads(x) for x in book.read_text().splitlines()] if book.exists() else []
    have = {(r["task"], r["setup"], r["n"]) for r in old}
    all_, lost = tasks(), out / "invalid.jsonl"
    names = a.only or list(all_)
    warm = [(names[0], s, -1) for s in a.setups]
    jobs = [(t, s, n) for t in names for s in a.setups for n in range(a.repeats)]
    random.Random(a.seed).shuffle(jobs)
    gone = [json.loads(x) for x in lost.read_text().splitlines()] if lost.exists() else []
    spent, running, stop, lock = sum(r["usd"] for r in old + gone), 0.0, [], threading.Lock()

    def do(job: tuple[str, str, int]) -> None:
        nonlocal spent, running
        if job in have:
            return
        most = AGENT_USD * len(all_[job[0]]["requests"])
        with lock:
            if stop:
                return
            if spent + running + most > a.cap_usd:
                stop.append(f"${spent:.2f} of ${a.cap_usd:.2f} is spent, and the next run might pass the cap")
                return
            running += most
        try:
            r = one(out, job[0], all_[job[0]], job[1], job[2], model=a.model)
        except BaseException as e:
            with lock:
                stop.append(f"{job}: {type(e).__name__}: {e}")
            raise
        with lock:
            running -= most
            spent += r["usd"]
            if r["invalid"]:                                     # not a result: kept apart, and run again next time
                stop.append(f"{job}: {r['invalid']}")
            with open(lost if r["invalid"] else book, "a") as f:
                f.write(json.dumps(r) + "\n")
            print(f"{r['task']:20}{r['setup']:8}{r['n']:3} {'right' if r['right'] else 'WRONG':6}${r['usd']:.3f} {r['seconds']:5.0f}s  "
                  f"spent ${spent:.2f}", flush=True)
    for batch in (warm, jobs):
        with ThreadPoolExecutor(a.at_once) as pool:
            list(pool.map(do, batch))
    if stop:
        print("STOPPED: " + "; ".join(stop) + "\nThe same command goes on from here.")
        return 1
    print(report([r for r in map(json.loads, book.read_text().splitlines()) if not r["warmup"]], all_))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
