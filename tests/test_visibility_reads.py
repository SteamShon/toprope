"""The read tools show a caller only what it may read (ADR-0073 §2, stage 1).

Before, `get_object`, `history` and `read_fact` returned every property of an object to any caller,
and there was no one place a rule about reading could be applied. Now they go through
`Execution.view` and `Execution.view_history`. The declaration cannot say `read` yet (stage 2), so
these tests hide a property the way stage 1 allows: by giving `Execution.may_read` a rule.

The hidden value is 7391, which appears nowhere else, so a leak is found by looking for it.
"""
import json

import pytest
import yaml
from test_bindings import DOMAIN
from test_mcp_server import NOW, payload, run

from mcp import Client
from toprope import gaps
from toprope.adapters.mcp import build_server
from toprope.decl import Domain
from toprope.exec import Execution
from toprope.identity import Caller, StaticIdentity
from toprope.semantics import Actor, Grant
from toprope.store import MemoryEventStore
from toprope.types import Command
from toprope.visibility import declared

SECRET = "7391"
SUP = Actor("sam", "person", ("support",))
FIN = Actor("fay", "person", ("finance",))
BOT = Actor("bot", "agent", ("support", "finance"))
IDS = StaticIdentity({"t-sup": Caller(SUP), "t-fin": Caller(FIN),
                      "t-bot": Caller(BOT, on_behalf_of=SUP, grant=Grant("g1", frozenset({"refund_order"})))})


def domain():
    return Domain.model_validate(yaml.safe_load(DOMAIN.replace("days_since_purchase: 3}", f"days_since_purchase: {SECRET}}}")))


def finance_only(obj, prop, c):
    return prop != "days_since_purchase" or "finance" in c.actor.roles


def make_ex(rule=finance_only):
    ex = Execution(domain(), MemoryEventStore(), IDS, clock=lambda: NOW)
    ex.seed_world()
    if rule is not None:
        ex.may_read = rule
    return ex


class As:
    def __init__(self, token): self.token = token
    def __call__(self): return self.token


def call(ex, token, tool, args):
    async def go():
        async with Client(build_server(ex, As(token))) as c:
            return await c.call_tool(tool, args)
    return run(go())


@pytest.fixture(autouse=True)
def log(tmp_path, monkeypatch):
    f = tmp_path / "gaps.jsonl"
    monkeypatch.setenv(gaps.ENV, str(f))
    gaps._forget()
    return f


def test_get_object_leaves_out_a_property_the_caller_may_not_read():
    ex = make_ex()
    out = payload(call(ex, "t-sup", "get_object", {"object_id": "O-1"}))
    assert out["status"] == "paid" and "days_since_purchase" not in out
    assert SECRET not in json.dumps(out)
    assert payload(call(ex, "t-fin", "get_object", {"object_id": "O-1"}))["days_since_purchase"] == int(SECRET)


def test_an_object_type_the_caller_may_not_read_is_not_found():
    ex = make_ex(lambda obj, prop, c: "finance" in c.actor.roles)
    assert "No object O-1" in payload(call(ex, "t-sup", "get_object", {"object_id": "O-1"}))["error"]
    assert SECRET not in json.dumps(payload(call(ex, "t-sup", "history", {"object_id": "O-1"})))


def test_history_leaves_out_the_hidden_change_and_the_params_that_set_it():
    ex = make_ex()
    ex.seed("Order", {"id": "O-2", "status": "paid"})
    system = Actor("system", "system", ("system",))
    assert ex._model.execute(Command(system, "read_age", "O-2", {"days": int(SECRET)}, "k1", NOW)).status == "ok"
    text = json.dumps(payload(call(ex, "t-sup", "history", {"object_id": "O-2"})))
    assert SECRET not in text and "hidden" in text
    assert SECRET in json.dumps(payload(call(ex, "t-fin", "history", {"object_id": "O-2"})))


def test_read_fact_says_a_hidden_fact_is_hidden_and_logs_no_missing_source(log):
    ex = make_ex()
    out = payload(call(ex, "t-sup", "read_fact", {"object_id": "O-1", "property": "days_since_purchase"}))
    assert out["answered"] is False and out["value"] is None and "hidden from you" in out["reason"]
    assert SECRET not in json.dumps(out) and gaps.read(log) == []


def test_declared_read_needs_the_role_for_an_agent_and_its_principal():
    d = domain()
    d.objects["Order"].properties["days_since_purchase"].read = ["finance"]   # stage 2's declaration
    may = declared(d)
    assert may("Order", "days_since_purchase", Caller(FIN))
    assert not may("Order", "days_since_purchase", Caller(SUP))
    assert not may("Order", "days_since_purchase", IDS.resolve("t-bot"))    # its principal lacks it
    assert may("Order", "status", Caller(SUP))


def test_the_command_line_shows_a_caller_what_it_may_read(tmp_path, monkeypatch, capsys):
    from toprope import exec as exec_module
    from toprope.adapters.cli import main
    p = tmp_path / "d.domain.yaml"
    p.write_text(DOMAIN.replace("days_since_purchase: 3}", f"days_since_purchase: {SECRET}}}"))
    ids = tmp_path / "ids.yaml"
    ids.write_text(yaml.safe_dump({"t-sup": {"id": "sam", "roles": ["support"]},
                                   "t-fin": {"id": "fay", "roles": ["finance"]}}))
    monkeypatch.setattr(exec_module, "declared", lambda d: finance_only, raising=False)
    base = ["--domain", str(p), "--store", f"sqlite:{tmp_path / 'e.db'}", "--identity", f"static:{ids}"]

    def out(*a, token):
        monkeypatch.setenv("TOPROPE_TOKEN", token)
        main(base + list(a))
        return capsys.readouterr().out
    assert SECRET not in out("--seed", "get", "O-1", token="t-sup")
    assert SECRET not in out("history", "O-1", token="t-sup")
    assert SECRET in out("get", "O-1", token="t-fin")
