"""Calls that got no answer: recorded as unknown, held, and found out (ADR-0062 §3)."""
import asyncio
import importlib
import sys
from pathlib import Path

import pytest
import yaml

from toprope import kernel
from toprope.adapters.mcp.cli import open_identity
from toprope.decl import load_domain
from toprope.exec import Execution
from toprope.handoff import Outbox
from toprope.proxy import (Binding, Upstream, UpstreamServices, build_proxy, check, confirm_binding, register,
                           resolve_unknown, resolve_unknown_by_person, unknown_effects)
from toprope.store import open_store

EX = Path(__file__).resolve().parents[1] / "examples/proxy"
DOMAIN, TOKENS = EX / "shop.domain.yaml", EX / "tokens.yaml"
READ_BACK = {"tool": "get_order", "done": "answer.status == 'refunded'"}


@pytest.fixture
def payments(monkeypatch):
    monkeypatch.syspath_prepend(str(EX))
    import payments_server
    yield importlib.reload(payments_server)
    sys.modules.pop("payments_server", None)
    kernel.UPSTREAM_SERVICES.clear()


class Gate:
    def __init__(self, payments, tmp_path, read_back=READ_BACK, acts=True):
        refund = {"action": "refund", "target": "order_id", "result": {"refund_id": "string"}, "load": "get_order"}
        if read_back:
            refund["read_back"] = read_back
        f = tmp_path / "b.yaml"
        f.write_text(yaml.safe_dump({"upstream": {"command": ["x"]},
                                     "tools": {"refund_order": refund, "get_order": {"read": True}}}))
        confirm_binding(f, open_identity(f"static:{TOKENS}").resolve("t-dana"))
        self.b = Binding.load(f)
        self.up = Upstream(payments.build())
        d = load_domain(DOMAIN)
        assert register(self.b, self.up.tools(), d) == [] and check(d, self.b) == []
        self.ids = open_identity(f"static:{TOKENS}")
        self.ex = Execution(d, open_store("memory"), self.ids, services=UpstreamServices(self.up))
        self.ex.seed_world()
        real = self.up.call
        self.lost, self.down = True, False

        def call(tool, args):                         # the refund's answer is lost; it may have acted first
            if self.lost and self.down:
                raise ConnectionError("the server cannot be reached")
            if tool == "refund_order" and self.lost:
                if acts:
                    real(tool, args)
                self.down = True                      # nor does it answer a read, until `lost` is over
                raise TimeoutError("no answer in 30 s")
            return real(tool, args)
        self.up.call = call

    def call(self, tool, args, key=None):
        from mcp import Client
        server = build_proxy(self.ex, self.b, self.up, lambda: "t-sam")

        async def go():
            async with Client(server) as c:
                r = await c.call_tool(tool, {**args, **({"idempotency_key": key} if key else {})})
                return ("error", r.content[0].text) if r.is_error else ("ok", r.structured_content)
        return asyncio.run(go())


def test_no_answer_is_recorded_as_unknown_and_holds_the_next_call(payments, tmp_path):
    g = Gate(payments, tmp_path)
    status, text = g.call("refund_order", {"order_id": "O-3", "amount": 5})
    assert status == "error" and "Recorded as unknown" in text and "--resolve" in text
    [eid] = unknown_effects(g.ex, "O-3")
    assert [e["status"] for e in Outbox(g.ex).followed("O-3")] == ["unknown"]     # what `toprope-run` shows
    status, text = g.call("refund_order", {"order_id": "O-3", "amount": 5}, key="again")
    assert status == "error" and "may have happened" in text and eid in text
    g.lost = False
    status, text = g.call("refund_order", {"order_id": "O-3", "amount": 5}, key="again")
    assert status == "error" and "showed that it worked" in text               # it is read back now,
    status, text = g.call("refund_order", {"order_id": "O-3", "amount": 5}, key="again")
    assert status == "error" and "already refunded" in text                       # and decided on
    assert payments.REFUNDS == [{"order_id": "O-3", "amount": 5}]                 # not twice


def test_reading_back_finds_it_happened_and_the_reply_takes_the_answer(payments, tmp_path):
    g = Gate(payments, tmp_path)
    g.call("refund_order", {"order_id": "O-3", "amount": 5})
    g.lost = False
    r = resolve_unknown(g.ex, g.b, g.up)
    assert [x["happened"] for x in r["happened"]] == [True] and r["still_unknown"] == []
    assert g.ex.state("O-3")["status"] == "refunded" and unknown_effects(g.ex, "O-3") == []


def test_reading_back_finds_it_did_not_happen_and_a_new_call_goes_through(payments, tmp_path):
    g = Gate(payments, tmp_path, acts=False)
    g.call("refund_order", {"order_id": "O-3", "amount": 5})
    g.lost = False
    r = resolve_unknown(g.ex, g.b, g.up)
    assert len(r["did_not_happen"]) == 1 and g.ex.state("O-3")["status"] == "paid"
    status, _ = g.call("refund_order", {"order_id": "O-3", "amount": 5}, key="new")
    assert status == "ok" and payments.REFUNDS == [{"order_id": "O-3", "amount": 5}]


def test_a_read_back_that_fails_leaves_it_unknown(payments, tmp_path):
    g = Gate(payments, tmp_path)
    g.call("refund_order", {"order_id": "O-3", "amount": 5})
    real = g.up.call
    g.up.call = lambda tool, args: (_ for _ in ()).throw(TimeoutError("still nothing")) if tool == "get_order" else real(tool, args)
    r = resolve_unknown(g.ex, g.b, g.up)
    assert r["happened"] == [] and "still nothing" in r["still_unknown"][0]["why"]
    assert len(unknown_effects(g.ex, "O-3")) == 1


def test_without_read_back_a_person_decides_and_an_agent_cannot(payments, tmp_path):
    g = Gate(payments, tmp_path, read_back=None)
    g.call("refund_order", {"order_id": "O-3", "amount": 5})
    [eid] = unknown_effects(g.ex, "O-3")
    assert "has no `read_back`" in resolve_unknown(g.ex, g.b, g.up)["still_unknown"][0]["why"]
    with pytest.raises(PermissionError, match="only a person"):
        resolve_unknown_by_person(g.ex, eid, True, g.ids.resolve("t-agent"))
    out = resolve_unknown_by_person(g.ex, eid, True, g.ids.resolve("t-dana"))
    assert out["happened"] and g.ex.state("O-3")["status"] == "refunded"
    assert g.ex.store.read(f"effect:{eid}")[-1].payload["decided_by"] == "dana"


def test_read_back_must_name_a_read_tool_and_a_check(payments, tmp_path):
    with pytest.raises(SystemExit, match="read_back"):
        Gate(payments, tmp_path, read_back={"tool": "get_order"})
