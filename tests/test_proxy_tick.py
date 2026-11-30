"""Periodic measurement through the proxy: a timer calls an upstream tool (ADR-0062 §4)."""
import asyncio
import importlib
import json
import sys
import threading
from pathlib import Path

import pytest
import yaml

from toprope import kernel
from toprope.adapters.mcp.cli import open_identity
from toprope.decl import Domain, load_yaml
from toprope.exec import Execution
from toprope.proxy import Binding, Ticker, Upstream, UpstreamServices, build_proxy, check, confirm_binding, register
from toprope.proxy.cli import build_parser
from toprope.store import open_store

EX = Path(__file__).resolve().parents[1] / "examples/proxy"
TOKENS = EX / "tokens.yaml"


@pytest.fixture
def payments(monkeypatch):
    monkeypatch.syspath_prepend(str(EX))
    import payments_server
    yield importlib.reload(payments_server)
    sys.modules.pop("payments_server", None)
    kernel.UPSTREAM_SERVICES.clear()


def measuring_shop() -> Domain:
    """The shop, plus a timer that reads each paid order's total from the server once."""
    r = load_yaml((EX / "shop.domain.yaml").read_text())
    r["objects"]["Order"]["properties"]["server_total"] = {"type": "number", "optional": True}
    r["actions"]["measure"] = {"description": "Read the order's total from the payments server.", "actor": ["system"],
                               "target": "Order", "effects": [{"call": "mcp:get_order", "with": {"order_id": "target.id"},
                                                               "reply": "record_measure"}]}
    r["actions"]["record_measure"] = {"description": "Record what was read.", "actor": ["external:kernel"],
                                      "target": "Order", "params": {"total": {"type": "number"}},
                                      "effects": [{"set": {"target.server_total": "params.total"}}]}
    for row in r["transitions"]["Order"]["matrix"].values():
        row.update(measure="paid", record_measure="paid") if "refund" in row and row["refund"] == "paid" else \
            row.update(measure="n/a", record_measure="n/a")
    r["timers"] = {"measure-paid": {"on": "Order", "in_state": "paid", "after": {"minutes": 0}, "do": "measure"}}
    return Domain.model_validate(r)


class Gate:
    def __init__(self, payments, tmp_path):
        f = tmp_path / "b.yaml"
        f.write_text(yaml.safe_dump({"upstream": {"command": ["x"]}, "tools": {
            "refund_order": {"action": "refund", "target": "order_id", "result": {"refund_id": "string"}},
            "get_order": {"action": "measure", "target": "order_id", "result": {"total": "number"}}}}))
        confirm_binding(f, open_identity(f"static:{TOKENS}").resolve("t-dana"))
        self.b = Binding.load(f)
        self.up = Upstream(payments.build())
        self.d = measuring_shop()
        assert register(self.b, self.up.tools(), self.d) == [] and check(self.d, self.b) == []
        self.ex = Execution(self.d, open_store("memory"), open_identity(f"static:{TOKENS}"),
                            services=UpstreamServices(self.up))
        self.ex.seed_world()


def test_a_tick_in_the_proxy_calls_the_upstream_tool_and_records_what_it_read(payments, tmp_path):
    g = Gate(payments, tmp_path)
    payments.ORDERS["O-3"]["total"] = 77.5
    audit = tmp_path / "audit.jsonl"
    report = Ticker(g.ex, 60, audit=audit).once()
    assert sorted((r["object"], r["status"]) for r in report) == [("O-3", "ok"), ("O-8", "ok")]
    assert g.ex.state("O-3")["server_total"] == 77.5 and g.ex.state("O-8")["server_total"] == 120.0
    before = len(g.ex.history("O-3"))
    payments.ORDERS["O-3"]["total"] = 1.0
    Ticker(g.ex, 60).once()                                    # once per entry into `paid`: the stored outcome
    assert len(g.ex.history("O-3")) == before and g.ex.state("O-3")["server_total"] == 77.5
    lines = [json.loads(x) for x in audit.read_text().splitlines()]        # the first tick's lines
    assert {(x["tick"], x["object"], x["status"]) for x in lines} == {("measure-paid", "O-3", "ok"),
                                                                       ("measure-paid", "O-8", "ok")}
    assert g.ex.services.last == {}                            # no answer is kept that nobody takes


def test_the_ticker_ticks_on_its_own_and_holds_the_gate_lock(payments, tmp_path):
    g = Gate(payments, tmp_path)
    lock = threading.Lock()
    with lock:                                                 # a gated call holds the gate: the tick waits
        t = Ticker(g.ex, 0.05, lock=lock).start()
        assert not t._stop.wait(0.3) and g.ex.state("O-3").get("server_total") is None
    for _ in range(100):
        if g.ex.state("O-3").get("server_total") is not None:
            break
        t._stop.wait(0.05)
    t.stop()
    assert g.ex.state("O-3")["server_total"] == 80.0 and not t._thread.is_alive()


def test_a_tool_only_system_takes_is_not_offered_to_the_agent(payments, tmp_path):
    g = Gate(payments, tmp_path)
    from mcp import Client

    async def names():
        async with Client(build_proxy(g.ex, g.b, g.up, lambda: "t-sam")) as c:
            return sorted(t.name for t in (await c.list_tools()).tools)
    assert asyncio.run(names()) == ["refund_order"]


def test_tick_every_is_a_positive_number_of_seconds(payments, tmp_path):
    assert build_parser().parse_args(["--domain", "d", "--binding", "b", "--tick-every", "300"]).tick_every == 300
    with pytest.raises(ValueError, match="above 0"):
        Ticker(Gate(payments, tmp_path).ex, 0)
