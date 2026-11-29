"""Sync and drift: the server holds the record (ADR-0062 §1)."""
import asyncio
import importlib
import json
import sys
from pathlib import Path

import pytest
import yaml

from toprope import kernel
from toprope.adapters.mcp.cli import open_identity
from toprope.decl import load_domain
from toprope.exec import Execution
from toprope.proxy import (DRIFT, Binding, Upstream, UpstreamServices, build_proxy, check, confirm_binding,
                           drift_of, register, resolve_drift, sync)
from toprope.proxy.cli import main as proxy_cli
from toprope.store import open_store

EX = Path(__file__).resolve().parents[1] / "examples/proxy"
DOMAIN, TOKENS = EX / "shop.domain.yaml", EX / "tokens.yaml"
TOOLS = {"refund_order": {"action": "refund", "target": "order_id", "result": {"refund_id": "string"},
                          "load": "get_order"},
         "get_order": {"read": True}, "list_orders": {"read": True}}
SYNC = {"Order": {"list": "list_orders", "id": "order_id"}}


@pytest.fixture
def payments(monkeypatch):
    monkeypatch.syspath_prepend(str(EX))
    import payments_server
    yield importlib.reload(payments_server)
    sys.modules.pop("payments_server", None)
    kernel.UPSTREAM_SERVICES.clear()


def binding(tmp_path, sync_=SYNC, tools=TOOLS, upstream=None):
    f = tmp_path / "b.yaml"
    f.write_text(yaml.safe_dump({"upstream": upstream or {"command": ["x"]}, "tools": tools, "sync": sync_}))
    confirm_binding(f, open_identity(f"static:{TOKENS}").resolve("t-dana"))
    return Binding.load(f)


class Gate:
    def __init__(self, payments, tmp_path):
        self.b = binding(tmp_path)
        self.up = Upstream(payments.build())
        d = load_domain(DOMAIN)
        assert register(self.b, self.up.tools(), d) == [] and check(d, self.b) == []
        self.ids = open_identity(f"static:{TOKENS}")
        self.ex = Execution(d, open_store("memory"), self.ids, services=UpstreamServices(self.up))
        self.ex.seed_world()

    def call(self, tool, args, token="t-sam"):
        from mcp import Client
        server = build_proxy(self.ex, self.b, self.up, lambda: token)

        async def go():
            async with Client(server) as c:
                r = await c.call_tool(tool, args)
                return ("error", r.content[0].text) if r.is_error else ("ok", r.structured_content)
        return asyncio.run(go())


def test_sync_records_the_servers_objects_and_what_changed(payments, tmp_path):
    g = Gate(payments, tmp_path)
    payments.ORDERS["O-3"]["days_since_purchase"] = 4                      # a fact changed on the server
    r = sync(g.ex, g.b, g.up)
    assert r["loaded"] == ["O-21"] and r["refreshed"] == ["O-3"] and r["drift"] == [] and r["missing"] == []
    assert g.ex.state("O-21")["days_since_purchase"] == 1
    assert g.ex.history("O-3")[-1].type == "OrderReadFromServer"


def test_a_stage_changed_around_the_gate_is_drift_and_holds_gated_calls(payments, tmp_path):
    g = Gate(payments, tmp_path)
    payments.ORDERS["O-3"]["status"] = "refunded"                            # refunded in the server's own console
    r = sync(g.ex, g.b, g.up)
    assert r["drift"] == [{"id": "O-3", "gate": "paid", "server": "refunded"}]
    assert g.ex.state("O-3")["status"] == "paid"                            # the stage stays the gate's
    status, text = g.call("refund_order", {"order_id": "O-3", "amount": 5})
    assert status == "error" and "O-3 drifted" in text and "--resolve-drift O-3" in text
    assert payments.REFUNDS == []                                           # nothing was sent


def test_load_records_drift_too(payments, tmp_path):
    g = Gate(payments, tmp_path)
    payments.ORDERS["O-3"]["status"] = "refunded"
    status, _ = g.call("refund_order", {"order_id": "O-3", "amount": 5})    # no sync: load sees it
    assert status == "error" and drift_of(g.ex, "O-3")["server"] == "refunded" and payments.REFUNDS == []


def test_only_a_person_resolves_drift_and_the_server_stage_becomes_the_gates(payments, tmp_path):
    g = Gate(payments, tmp_path)
    payments.ORDERS["O-3"]["status"] = "refunded"
    sync(g.ex, g.b, g.up)
    with pytest.raises(PermissionError, match="only a person"):
        resolve_drift(g.ex, "O-3", "server", g.ids.resolve("t-agent"))
    assert resolve_drift(g.ex, "O-3", "server", g.ids.resolve("t-dana"))["stage"] == "refunded"
    assert g.ex.state("O-3")["status"] == "refunded" and drift_of(g.ex, "O-3") is None
    assert g.ex.store.read(DRIFT + "O-3")[-1].actor["id"] == "dana"
    status, text = g.call("refund_order", {"order_id": "O-3", "amount": 5})
    assert status == "error" and "already refunded" in text                 # the gate's rules, on the true stage


def test_keeping_the_gates_stage_lets_calls_through_while_the_server_still_differs(payments, tmp_path):
    g = Gate(payments, tmp_path)
    payments.ORDERS["O-3"]["status"] = "refunded"
    sync(g.ex, g.b, g.up)
    resolve_drift(g.ex, "O-3", "gate", g.ids.resolve("t-dana"))
    status, _ = g.call("refund_order", {"order_id": "O-3", "amount": 5})
    assert status == "ok" and payments.REFUNDS == [{"order_id": "O-3", "amount": 5}]


def test_an_object_the_server_no_longer_lists_is_missing_not_removed(payments, tmp_path):
    g = Gate(payments, tmp_path)
    del payments.ORDERS["O-8"]
    r = sync(g.ex, g.b, g.up)
    assert r["missing"] == ["O-8"] and g.ex.state("O-8")["status"] == "paid"
    assert g.ex.store.read(DRIFT + "O-8")[-1].type == "MissingOnServer"
    assert sync(g.ex, g.b, g.up)["missing"] == ["O-8"] and len(g.ex.store.read(DRIFT + "O-8")) == 1


def test_a_sync_list_tool_must_be_bound_read_only(tmp_path):
    b = binding(tmp_path, tools={**TOOLS, "list_orders": {"action": "refund", "target": "order_id"}})
    assert any("does not mark `read: true`" in p for p in check(load_domain(DOMAIN), b))
    b = binding(tmp_path, sync_={"Parcel": {"list": "list_orders", "id": "order_id"}})
    assert any("sync names Parcel" in p for p in check(load_domain(DOMAIN), b))


def test_a_binding_without_sync_hashes_as_before():
    old = Binding.load(EX / "binding.yaml")
    assert old.unconfirmed() is None and old.sync == {}


def test_the_command_syncs_and_fails_on_drift(tmp_path, capsys, monkeypatch):
    up = {"command": [sys.executable, str(EX / "payments_server.py")]}
    f = tmp_path / "b.yaml"
    f.write_text(yaml.safe_dump({"upstream": up, "tools": TOOLS, "sync": SYNC}))
    confirm_binding(f, open_identity(f"static:{TOKENS}").resolve("t-dana"))
    store = f"sqlite:{tmp_path / 'g.db'}"
    proxy_cli(["--sync", "--domain", str(DOMAIN), "--binding", str(f), "--store", store])
    r = json.loads(capsys.readouterr().out)
    assert r["loaded"] == ["O-21", "O-3", "O-8"] and r["drift"] == []
