"""One life for every upstream call, whoever started it (ADR-0074 §2)."""
import asyncio
import threading
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from toprope import kernel, proxy
from toprope.adapters.mcp.cli import open_identity
from toprope.decl import Domain, load_yaml
from toprope.exec import Execution
from toprope.handoff import Outbox
from toprope.proxy import (Binding, Ticker, Upstream, UpstreamServices, build_proxy, check, confirm_binding, drift_of,
                           register, resolve_unknown, resolve_unknown_by_person, sync, unknown_effects)
from toprope.store import open_store

EX = Path(__file__).resolve().parents[1] / "examples/proxy"
IDS = open_identity(f"static:{EX / 'tokens.yaml'}")
KERNEL = ["external:kernel"]


@pytest.fixture(autouse=True)
def _no_leftover_tools():
    yield
    kernel.UPSTREAM_SERVICES.clear()


class Shop:
    """A server with one product, whose numbers may be text, and which logs what it did."""

    def __init__(self, text=False):
        self.products, self.acts, self.reads = {"P-1": {"stage": "live", "stock": 10}}, [], []
        self.text, self.m = text, MCPServer(name="shop")

        @self.m.tool()
        def set_stock(product: str, stock: int) -> dict:
            self.acts.append(("set", product, stock))
            self.products[product]["stock"] = stock
            return {"receipt": "R-1"}

        @self.m.tool()
        def retire(product: str) -> dict:
            self.acts.append(("retire", product))
            self.products[product]["stage"] = "retired"
            return {}

        @self.m.tool()
        def create_product(product: str, stock: int) -> dict:
            self.acts.append(("create", product, stock))
            self.products[product] = {"stage": "live", "stock": stock}
            return {}

        @self.m.tool(annotations={"readOnlyHint": True})
        def get_product(product: str) -> dict:
            self.reads.append(product)
            if product not in self.products:
                raise ToolError("no such product")
            p = self.products[product]
            return {"id": product, **p, "stock": str(p["stock"]) if self.text else p["stock"]}

        @self.m.tool(annotations={"readOnlyHint": True})
        def list_products() -> dict:
            return {"items": [{"id": i, **p} for i, p in self.products.items()]}


def domain(edit=None) -> Domain:
    def call(tool, reply, **with_):
        return [{"call": f"mcp:{tool}", "with": {"product": "target.id", **with_}, "reply": reply}]

    def reply(**params):
        return {"description": "Record the answer.", "actor": KERNEL, "target": "Product",
                "params": {"ok": {"type": "boolean"}, **params}, "effects": []}
    stages = {"live": {"set_stock": "live", "restock": "live", "stocked": "live", "retire": "retiring", "retired": "n/a",
                       "made": "live"},
              "retiring": {"set_stock": {"deny": "It is being retired."}, "restock": "n/a", "stocked": "n/a",
                           "retire": {"deny": "It is being retired."}, "retired": "retired", "made": "n/a"},
              "retired": {"set_stock": {"deny": "It is retired."}, "restock": "n/a", "stocked": "n/a",
                          "retire": {"deny": "It is retired."}, "retired": "n/a", "made": "n/a"}}
    raw = {
        "domain": "shop", "version": 1, "roles": ["support"],
        "objects": {"Product": {"description": "A product.", "properties": {
            "stage": {"enum": list(stages)}, "stock": {"type": "integer"}}}},
        "actions": {
            "set_stock": {"description": "Set the stock.", "actor": ["support"], "target": "Product",
                          "params": {"stock": {"type": "integer"}},
                          "effects": call("set_stock", "stocked", stock="params.stock")},
            "restock": {"description": "Refill on a timer.", "actor": ["system"], "target": "Product",
                        "effects": call("set_stock", "stocked", stock="15")},
            "stocked": reply(),
            "retire": {"description": "Retire it.", "actor": ["support"], "target": "Product",
                       "effects": call("retire", "retired")},
            "retired": reply(),
            "create": {"description": "Add one.", "actor": ["support"], "creates": "Product",
                       "params": {"stock": {"type": "integer"}},
                       "effects": [{"set": {"target.stock": "params.stock"}},
                                   *call("create_product", "made", stock="params.stock")]},
            "made": reply()},
        "transitions": {"Product": {"field": "stage", "initial": "live", "matrix": stages}},
        "world": {"fixtures": [{"Product": {"id": "P-1", "stage": "live", "stock": 10}}]}}
    if edit:
        edit(raw)
    return Domain.model_validate(raw)


def tools(**set_stock):
    return {"set_stock": {"action": "set_stock", "target": "product", "load": "get_product",
                          "read_back": {"tool": "get_product", "done": "answer.stock == params.stock"}, **set_stock},
            "retire": {"action": "retire", "target": "product", "load": "get_product",
                       "read_back": {"tool": "get_product", "done": "answer.stage == 'retired'"}},
            "create_product": {"action": "create", "new_id": "product",
                               "read_back": {"tool": "get_product", "done": "answer.stock == params.stock"}},
            "get_product": {"read": True}, "list_products": {"read": True}}


class Gate:
    def __init__(self, tmp_path, shop=None, d=None, tools_=None, store="memory"):
        self.shop, self.d = shop or Shop(), d or domain()
        f = tmp_path / "b.yaml"
        f.write_text(yaml.safe_dump({"upstream": {"command": ["x"]}, "tools": tools_ or tools(),
                                     "sync": {"Product": {"list": "list_products", "id": "id"}}}))
        confirm_binding(f, IDS.resolve("t-dana"))
        self.b = Binding.load(f)
        self.up = Upstream(self.shop.m)
        self.problems = register(self.b, self.up.tools(), self.d) + check(self.d, self.b)
        self.ex = Execution(self.d, open_store(store), IDS, services=UpstreamServices(self.up))
        self.ex.seed_world()
        self.real = self.up.call
        self.server = build_proxy(self.ex, self.b, self.up, lambda: "t-dana")

    def lose(self, tool, *, acts=True, error=TimeoutError, reads=False):
        """`tool`'s next answers are lost; it may have acted first. From then on the server cannot be reached,
        until `back()`; with `reads`, only the answer was lost."""
        lost = []

        def call(name, args):
            if name == tool:
                if acts:
                    self.real(name, args)
                lost.append(name)
                raise error("no answer")
            if lost and not reads:
                raise ConnectionError("the server cannot be reached")
            return self.real(name, args)
        self.up.call = call

    def back(self):
        self.up.call = self.real

    def call(self, tool, key=None, **args):
        async def go():
            async with Client(self.server) as c:
                r = await c.call_tool(tool, {**args, **({"idempotency_key": key} if key else {})})
                return ("error", r.content[0].text) if r.is_error else ("ok", r.structured_content)
        return asyncio.run(go())

    def resolve(self):
        return resolve_unknown(self.ex, self.b, self.up)

    def events(self, eid):
        return [e.type for e in self.ex.store.read(f"effect:{eid}")]


# -- the proxy dies during a call -------------------------------------------------------------------
@pytest.mark.parametrize("store", ["memory", "sqlite"])
def test_a_call_the_proxy_died_in_is_unknown_and_never_sent_again(tmp_path, store):
    g = Gate(tmp_path, store=store if store == "memory" else f"sqlite:{tmp_path / 'g.db'}")
    g.lose("set_stock", error=KeyboardInterrupt)            # the process ends after the server acted
    with pytest.raises(KeyboardInterrupt):
        g.ex.submit("t-dana", "set_stock", "P-1", {"stock": 15}, "proxy:k1")
    [eid] = unknown_effects(g.ex, "P-1")
    assert g.events(eid) == ["EffectSent"]                  # recorded before it was sent
    assert [e["status"] for e in Outbox(g.ex).followed("P-1")] == ["unknown"]
    status, text = g.call("set_stock", "k1", product="P-1", stock=15)      # the same call, the same key
    assert status == "error" and eid in text and "--resolve" in text
    g.ex.dispatch()                                         # nor by the outbox's own retry
    status, text = g.call("set_stock", "k2", product="P-1", stock=15)
    assert status == "error" and "may have happened" in text
    assert g.shop.acts == [("set", "P-1", 15)]
    g.back()
    assert [r["effect"] for r in g.resolve()["happened"]] == [eid]
    assert unknown_effects(g.ex, "P-1") == []


def test_a_person_can_decide_a_call_the_proxy_died_in(tmp_path):
    g = Gate(tmp_path)
    g.lose("retire", error=KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        g.ex.submit("t-dana", "retire", "P-1", {}, "proxy:k1")
    [eid] = unknown_effects(g.ex, "P-1")
    resolve_unknown_by_person(g.ex, eid, True, IDS.resolve("t-dana"))
    assert g.ex.state("P-1")["stage"] == "retired" and unknown_effects(g.ex, "P-1") == []


# -- a timer, or any caller, on an object with an open call ------------------------------------------
def with_timer(raw):
    raw["timers"] = {"refill": {"on": "Product", "in_state": "live", "after": {"minutes": 0}, "do": "restock"}}


def test_a_timer_waits_for_an_open_call_then_fires(tmp_path):
    g = Gate(tmp_path, d=domain(with_timer))
    g.lose("set_stock")
    g.call("set_stock", product="P-1", stock=12)
    [r] = Ticker(g.ex, 60).once()
    assert (r["status"], r["code"]) == ("denied", "unknown") and g.shop.acts == [("set", "P-1", 12)]
    g.back()
    g.resolve()
    [r] = Ticker(g.ex, 60).once()                           # the refusal did not use up the timer
    assert r["status"] == "ok" and g.shop.acts == [("set", "P-1", 12), ("set", "P-1", 15)]


def test_a_timer_reads_the_object_first_and_stops_at_drift(tmp_path):
    g = Gate(tmp_path, d=domain(with_timer))
    g.shop.products["P-1"]["stage"] = "retired"             # retired in the server's own console
    [r] = Ticker(g.ex, 60).once()
    assert (r["status"], r["code"]) == ("denied", "drift") and g.shop.acts == []
    assert drift_of(g.ex, "P-1")["server"] == "retired"


def test_a_fired_timer_does_not_read_the_server_at_every_tick(tmp_path):
    g = Gate(tmp_path, d=domain(with_timer))
    Ticker(g.ex, 60).once()
    reads = len(g.shop.reads)
    assert reads == 1
    Ticker(g.ex, 60).once()
    assert len(g.shop.reads) == reads and len(g.shop.acts) == 1


# -- the read-back's values ---------------------------------------------------------------------------
def test_text_beside_a_number_is_read_as_one_when_the_server_sends_text():
    from toprope.expr import parse
    done, roots = parse("answer.stock == params.stock"), {"answer": {"stock": 15}, "params": {"stock": "15"}}
    assert proxy.decide_done(done, roots, text_numbers=True) is True        # the tool takes text too
    assert isinstance(proxy.decide_done(done, roots), str)


@pytest.mark.parametrize("done, answer, expected", [
    ("answer.a == '10'", {"a": "10.0"}, None),              # one number, or two names
    ("answer.a == '10'", {"a": "10"}, True),
    ("answer.a == '10'", {"a": "11"}, False),
    ("answer.a > '9'", {"a": "10"}, True),                  # as numbers, not as letters
    ("answer.a + answer.b == 10", {"a": "5", "b": "5"}, True),
])
def test_numbers_sent_as_text_on_both_sides(done, answer, expected):
    from toprope.expr import parse
    says = proxy.decide_done(parse(done), {"answer": answer, "params": {}}, text_numbers=True)
    assert (says if isinstance(says, bool) else None) is expected


def test_a_read_back_reads_numbers_sent_as_text(tmp_path):
    g = Gate(tmp_path, shop=Shop(text=True), tools_=tools(text_numbers=True))
    g.lose("set_stock")
    g.call("set_stock", product="P-1", stock=15)
    g.back()
    r = g.resolve()
    assert len(r["happened"]) == 1 and r["did_not_happen"] == []


@pytest.mark.parametrize("shown", ["15", None])
def test_a_value_that_cannot_be_compared_settles_nothing(tmp_path, shown):
    g = Gate(tmp_path)
    g.lose("set_stock")
    g.call("set_stock", product="P-1", stock=15)
    g.back()
    g.shop.products["P-1"]["stock"] = shown                 # text where a number is declared, or nothing
    r = g.resolve()
    assert r["happened"] == r["did_not_happen"] == [] and "answer.stock" in r["still_unknown"][0]["why"]


@pytest.mark.parametrize("done, answer, expected", [
    ("answer.a == null or answer.b == 5", {"a": None}, True),
    ("answer.a != 5", {"a": "5"}, None),
    ("not (answer.a == 5)", {}, None),
    ("answer.a in [4, 5]", {"a": "5"}, None),
    ("answer.a in [4, 5]", {"a": 6}, False),
    ("answer.a == 5 and answer.b == 5", {"a": 4}, False),
    ("answer.a == 5.0", {"a": 5}, True),
    ("count(answer.refunds) > 0", {}, None),
    ("exists(answer.refund_id)", {}, False),
    ("any(answer.items, i, i.qty == 5)", {"items": [{"qty": "5"}]}, None),
    ("any(answer.items, i, i.qty == 5)", {"items": [{"qty": "5"}, {"qty": 5}]}, True),
    ("all(answer.items, i, i.qty == 5)", {"items": [{"qty": 4}, {}]}, False),
    ("count(answer.items, i, i.qty == 5) == 1", {"items": [{"qty": 5}, {"qty": 4}]}, True),
    ("subset([5], answer.ids)", {"ids": ["5"]}, None),
    ("answer.ids == [5]", {"ids": ["5"]}, None),
    ("answer.ids == [5, 'x']", {"ids": ["5", "x"]}, None),
    ("answer.a in [null, 5]", {"a": "5"}, None),
    ("answer.a in [null, 5]", {}, True),
    ("5 in [answer.a, answer.b]", {"b": 7}, None),
    ("5 in [answer.a, answer.b]", {"b": 5}, True),
])
def test_what_done_can_tell(done, answer, expected):
    from toprope.expr import parse
    why = proxy.decide_done(parse(done), {"answer": answer, "params": {}})
    assert (why if isinstance(why, bool) else None) is expected


# -- drift while a call is open -----------------------------------------------------------------------
def test_asking_again_while_held_records_no_drift(tmp_path):
    g = Gate(tmp_path)
    g.lose("retire")
    g.call("retire", product="P-1")
    g.call("retire", "again", product="P-1")
    g.back()
    r = sync(g.ex, g.b, g.up)                               # nor does a sync
    assert drift_of(g.ex, "P-1") is None and r["drift"] == [] and r["held"] == ["P-1"]
    g.resolve()
    assert g.ex.state("P-1")["stage"] == "retired" and sync(g.ex, g.b, g.up)["drift"] == []


def test_settling_a_call_closes_the_drift_it_explains(tmp_path):
    g = Gate(tmp_path)
    g.lose("retire")
    g.call("retire", product="P-1")
    g.back()
    proxy._drift_event(g.ex, "P-1", "Product", "DriftObserved",     # as a proxy before ADR-0074 recorded it
                       {"gate": "retiring", "server": "retired", "field": "stage", "source": "get_product"})
    g.resolve()
    assert g.ex.state("P-1")["stage"] == "retired" and drift_of(g.ex, "P-1") is None


# -- the reply ----------------------------------------------------------------------------------------
def can_reopen(raw):
    """`retired` records whether the call worked; a product whose retiring failed can be reopened."""
    raw["objects"]["Product"]["properties"]["failed"] = {"type": "boolean", "optional": True}
    raw["actions"]["retired"]["effects"] = [{"set": {"target.failed": "params.ok == false"}}]
    raw["actions"]["reopen"] = {"description": "Back on sale.", "actor": ["support"], "target": "Product", "effects": [],
                                "preconditions": [{"id": "failed", "check": "target.failed == true",
                                                   "reason": "It is still being retired."}]}
    m = raw["transitions"]["Product"]["matrix"]
    m["retiring"]["retired"] = "retiring"
    for row, to in zip(m.values(), ("n/a", "live", "n/a"), strict=True):
        row["reopen"] = to


def test_a_call_that_did_not_happen_runs_its_reply(tmp_path):
    g = Gate(tmp_path, d=domain(can_reopen))
    assert g.problems == []
    g.lose("retire", acts=False)
    g.call("retire", product="P-1")
    g.back()
    assert not g.ex.submit("t-dana", "reopen", "P-1", {}, "r1").ok
    assert len(g.resolve()["did_not_happen"]) == 1
    assert g.ex.state("P-1")["failed"] is True
    assert g.ex.submit("t-dana", "reopen", "P-1", {}, "r2").ok      # not left in between
    g.call("retire", "again", product="P-1")
    assert g.shop.acts == [("retire", "P-1")]


def test_a_person_saying_it_did_not_happen_runs_the_reply_too(tmp_path):
    g = Gate(tmp_path, d=domain(can_reopen))
    g.lose("retire", acts=False)
    g.call("retire", product="P-1")
    kernel.UPSTREAM_SERVICES.clear()                        # `--resolve-unknown` opens no upstream
    [eid] = unknown_effects(g.ex, "P-1")
    resolve_unknown_by_person(g.ex, eid, False, IDS.resolve("t-dana"))
    assert g.ex.state("P-1")["failed"] is True
    assert g.ex.store.read(f"effect:{eid}")[-1].payload["decided_by"] == "dana"


def needs_receipt(raw):
    raw["actions"]["stocked"]["params"]["receipt"] = {"type": "string"}


def test_a_reply_that_is_refused_keeps_the_call_open_until_a_person_decides(tmp_path):
    g = Gate(tmp_path, d=domain(needs_receipt), tools_=tools(result={"receipt": "string"}))
    g.lose("set_stock")
    g.call("set_stock", product="P-1", stock=15)
    g.back()
    [eid] = unknown_effects(g.ex, "P-1")
    r = g.resolve()                                         # get_product shows no receipt
    assert r["happened"] == [] and "receipt" in r["still_unknown"][0]["why"]
    assert unknown_effects(g.ex, "P-1") == [eid]
    out = resolve_unknown_by_person(g.ex, eid, True, IDS.resolve("t-dana"))     # a person can always close it
    assert out["status"] == "rejected" and "receipt" in out["reason"] and unknown_effects(g.ex, "P-1") == []


def refuses_once(raw):
    raw["actions"]["stocked"]["preconditions"] = [
        {"id": "low", "check": "target.stock < 12", "reason": "The stock is not low."}]


def test_a_server_that_acted_with_its_reply_refused_is_not_a_success(tmp_path):
    g = Gate(tmp_path, d=domain(refuses_once))
    g.shop.products["P-1"]["stock"] = 20                    # the load reads 20: `stocked` will refuse
    status, text = g.call("set_stock", product="P-1", stock=5)
    assert status == "error" and "stocked was refused" in text and "--resolve" in text
    assert "not low" not in text and "20" not in text        # the reason is worded for the kernel, which reads everything
    assert "The stock is not low" in g.resolve()["still_unknown"][0]["why"]
    [eid] = unknown_effects(g.ex, "P-1")
    with pytest.raises(LookupError, match="the server answered that .* worked"):     # also after a read-back
        resolve_unknown_by_person(g.ex, eid, False, IDS.resolve("t-dana"))
    assert g.shop.acts == [("set", "P-1", 5)]
    status, _ = g.call("set_stock", "again", product="P-1", stock=5)
    assert status == "error" and len(g.shop.acts) == 1      # held, not sent twice
    sync(g.ex, g.b, g.up)                                   # the gate now knows the stock is 5
    r = g.resolve()
    assert len(r["happened"]) == 1 and unknown_effects(g.ex, "P-1") == []       # the reply is asked anew


# -- a tool that creates an object ---------------------------------------------------------------------
def test_a_creating_call_is_read_back_by_its_new_id(tmp_path):
    g = Gate(tmp_path)
    assert g.problems == []
    g.lose("create_product")
    g.call("create_product", product="P-9", stock=7)
    g.back()
    r = g.resolve()
    assert [x["object"] for x in r["happened"]] == ["P-9"] and r["still_unknown"] == []


# -- before it starts ------------------------------------------------------------------------------------
def test_the_read_back_tool_must_take_the_objects_argument(tmp_path):
    t = tools(read_back={"tool": "list_products", "done": "answer.stock == params.stock"})
    assert any("reads back with list_products, which takes no `product` argument" in p
               for p in Gate(tmp_path, tools_=t).problems)


# -- two calls of one action ------------------------------------------------------------------------------
def test_an_actions_second_call_waits_for_its_first(tmp_path):
    def two(raw):
        raw["actions"]["set_stock"]["effects"].append(
            {"call": "mcp:retire", "with": {"product": "target.id"}, "reply": "stocked"})
    t = tools()
    t["retire"]["action"] = "set_stock"
    g = Gate(tmp_path, d=domain(two), tools_=t)
    g.lose("set_stock")
    g.call("set_stock", "k1", product="P-1", stock=12)
    g.back()
    assert g.shop.acts == [("set", "P-1", 12)]
    g.resolve()
    g.call("set_stock", "k1", product="P-1", stock=12)      # the same call goes on where it stopped
    assert g.shop.acts == [("set", "P-1", 12), ("retire", "P-1")]
    assert g.resolve()["still_unknown"] == []


def test_an_action_whose_second_call_waits_says_so(tmp_path):
    def two(raw):
        raw["actions"]["set_stock"]["effects"].insert(
            0, {"call": "mcp:retire", "with": {"product": "target.id"}, "reply": "stocked"})
    t = tools()
    t["retire"]["action"] = "set_stock"
    g = Gate(tmp_path, d=domain(two), tools_=t)
    g.lose("retire")
    status, text = g.call("set_stock", "k1", product="P-1", stock=12)
    assert status == "error" and "it waits for mcp:retire:" in text and g.shop.acts == [("retire", "P-1")]


# -- what is known already comes before a new look or a new claim (review of #385) -----------------------
def test_a_call_the_server_answered_is_never_settled_as_not_happened(tmp_path):
    g = Gate(tmp_path, d=domain(refuses_once), tools_=tools(result={"receipt": "string"}))
    g.shop.products["P-1"]["stock"] = 20
    g.call("set_stock", "k1", product="P-1", stock=5)       # done, and its reply refused
    g.shop.products["P-1"]["stock"] = 4                     # then someone sells one: `done` no longer holds
    r = g.resolve()
    assert r["did_not_happen"] == [] and "stocked was refused" in r["still_unknown"][0]["why"]
    g.call("set_stock", "k2", product="P-1", stock=5)
    assert g.shop.acts == [("set", "P-1", 5)]
    sync(g.ex, g.b, g.up)
    [h] = g.resolve()["happened"]                           # the reply is accepted now, `done` or not
    assert g.ex.store.read(f"effect:{h['effect']}")[-1].payload["result"]["receipt"] == "R-1"


def stop_before_the_outcome(g, *args):
    """The process ends after the reply is applied, before the call's outcome is written."""
    real = Outbox._resolve
    Outbox._resolve = lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt())
    try:
        with pytest.raises(KeyboardInterrupt):
            g.ex.submit("t-dana", *args)
    finally:
        Outbox._resolve = real


def test_a_reply_already_applied_stands_against_a_later_read(tmp_path):
    g = Gate(tmp_path)
    stop_before_the_outcome(g, "set_stock", "P-1", {"stock": 15}, "k1")
    g.shop.products["P-1"]["stock"] = 14
    r = g.resolve()
    assert len(r["happened"]) == 1 and r["did_not_happen"] == []
    assert len([e for e in g.ex.history("P-1") if e.type == "ProductStocked"]) == 1


def test_a_reply_already_applied_stands_against_a_persons_no(tmp_path):
    g = Gate(tmp_path)
    stop_before_the_outcome(g, "retire", "P-1", {}, "k1")
    [eid] = unknown_effects(g.ex, "P-1")
    with pytest.raises(LookupError, match="the server answered that .* worked"):
        resolve_unknown_by_person(g.ex, eid, False, IDS.resolve("t-dana"))
    assert unknown_effects(g.ex, "P-1") == [eid]
    out = resolve_unknown_by_person(g.ex, eid, True, IDS.resolve("t-dana"))
    assert out["happened"] is True and g.ex.state("P-1")["stage"] == "retired"
    assert g.events(eid)[-1] == "EffectSucceeded"


@pytest.mark.parametrize("decide", ["read back", "yes"])
def test_a_call_whose_reply_the_proxy_died_in_can_be_settled(tmp_path, decide):
    g = Gate(tmp_path, store=f"sqlite:{tmp_path / 'g.db'}")
    real = g.ex._model._run

    def dies(cmd):
        if cmd.action == "retired":
            raise KeyboardInterrupt
        return real(cmd)
    g.ex._model._run, release = dies, g.ex.store.release
    g.ex.store.release = lambda key: None                   # a killed process releases nothing
    with pytest.raises(KeyboardInterrupt):
        g.ex.submit("t-dana", "retire", "P-1", {}, "k1")
    g.ex._model._run, g.ex.store.release = real, release
    [eid] = unknown_effects(g.ex, "P-1")
    if decide == "read back":
        assert len(g.resolve()["happened"]) == 1
    else:
        assert resolve_unknown_by_person(g.ex, eid, True, IDS.resolve("t-dana"))["happened"] is True
    assert unknown_effects(g.ex, "P-1") == []


def makes_a_receipt(raw):
    raw["objects"]["Receipt"] = {"description": "A receipt.", "properties": {"note": {"type": "string", "optional": True}}}
    raw["actions"]["issued"] = {"description": "Keep it.", "actor": KERNEL, "creates": "Receipt",
                                "params": {"ok": {"type": "boolean"}}, "effects": []}
    raw["actions"]["set_stock"]["effects"][0]["reply"] = "issued"


def test_a_creating_reply_without_an_id_is_not_a_failure(tmp_path):
    g = Gate(tmp_path, d=domain(makes_a_receipt), tools_=tools(result={"id": "string"}))
    g.lose("set_stock")
    g.call("set_stock", "k1", product="P-1", stock=15)
    g.back()
    [eid] = unknown_effects(g.ex, "P-1")
    r = g.resolve()                                         # the read shows P-1's own id, not a receipt's
    assert r["happened"] == [] and "no `id`" in r["still_unknown"][0]["why"]
    resolve_unknown_by_person(g.ex, eid, True, IDS.resolve("t-dana"))
    assert g.events(eid)[-1] == "EffectSucceeded"           # a person said it happened: never "try again"
    assert g.call("set_stock", "k1", product="P-1", stock=15)[0] == "ok" and len(g.shop.acts) == 1


# -- a reaction or a handoff that meets a held object -----------------------------------------------------
def pays_and_restocks(raw):
    raw["objects"]["Order"] = {"description": "An order.", "properties": {"paid": {"type": "boolean"}}}
    raw["links"] = {"product": {"from": "Order", "to": "Product", "cardinality": "many-to-one"}}
    raw["actions"]["pay"] = {"description": "Pay it.", "actor": ["support"], "target": "Order",
                             "effects": [{"set": {"target.paid": "true"}}]}
    raw["reactions"] = {"refill": {"on": "Order", "when": "new.paid == true", "do": "restock", "to": "product"}}
    raw["world"]["fixtures"].append({"Order": {"id": "O-1", "product": "P-1", "paid": False}})


@pytest.mark.parametrize("why", ["unknown", "unreadable"])
def test_a_held_reaction_waits_and_runs_once(tmp_path, why):
    g = Gate(tmp_path, d=domain(pays_and_restocks))
    if why == "unknown":
        g.lose("set_stock")
        g.call("set_stock", product="P-1", stock=12)
        g.back()
    else:
        g.lose("get_product", acts=False)
    before = list(g.shop.acts)
    assert g.ex.submit("t-dana", "pay", "O-1", {}, "p1").ok and g.shop.acts == before
    [a] = [a for a in g.ex.attempts("O-1") if a.type == "ReactionHeld"]
    assert (a.payload["object"], a.payload["code"]) == ("P-1", why)
    g.ex.tick()                                             # still held: it waits, noted once
    assert g.shop.acts == before and len([a for a in g.ex.attempts("O-1") if a.type == "ReactionHeld"]) == 1
    g.back()
    g.resolve() if why == "unknown" else g.ex.tick()
    g.ex.tick()
    assert g.shop.acts == [*before, ("set", "P-1", 15)]


def test_a_handoff_to_a_held_object_stays_pending(tmp_path):
    from toprope.handoff import HandoffTransport, Pending
    from toprope.types import Event
    g = Gate(tmp_path)

    class To(HandoffTransport):
        def deliver(self, domain, handoff, action, target, params, handoff_id, origin):
            return g.ex.receive_handoff(handoff, action, target, params, handoff_id, origin)
    asked = Event("HandoffRequested", "O-1", "Order", at=g.ex.clock(), actor=None, kind="outbox", version=1,
                  payload={"handoff": "h", "to": {"domain": "shop", "action": "restock"}, "target": "P-1", "params": {}})
    p = Pending("h:O-1@1", asked)
    g.lose("get_product", acts=False)
    assert Outbox(g.ex)._handoff(p, To())["result"] == "pending"
    g.back()
    assert Outbox(g.ex)._handoff(p, To())["result"] == "HandoffDelivered" and len(g.shop.acts) == 1


# -- the second review of #385 ------------------------------------------------------------------------------
def killed_while_reading(g, act):
    """The process ends while it reads the object, before the call: nothing it holds is released."""
    g.lose("get_product", acts=False, error=KeyboardInterrupt)
    release, g.ex.store.release = g.ex.store.release, lambda key: None
    with pytest.raises(KeyboardInterrupt):
        act()
    g.ex.store.release = release
    g.back()


@pytest.mark.parametrize("store", ["memory", "sqlite", "jsonl"])
def test_a_proxy_killed_while_reading_leaves_no_key_stuck(tmp_path, store):
    g = Gate(tmp_path, d=domain(with_timer), store=store if store == "memory" else f"{store}:{tmp_path / 'g'}")
    killed_while_reading(g, lambda: g.ex.submit("t-dana", "set_stock", "P-1", {"stock": 12}, "proxy:k1"))
    killed_while_reading(g, g.ex.tick)
    assert g.shop.acts == [] and g.call("set_stock", "k1", product="P-1", stock=12)[0] == "ok"
    [r] = g.ex.tick()
    assert r["status"] == "ok" and g.shop.acts == [("set", "P-1", 12), ("set", "P-1", 15)]


def reply_without_ok(raw):
    raw["actions"]["stocked"]["params"] = {}
    raw["actions"]["retired"]["params"] = {}


def test_an_applied_reply_without_ok_is_never_taken_for_not_happened(tmp_path):
    g = Gate(tmp_path, d=domain(reply_without_ok))
    stop_before_the_outcome(g, "set_stock", "P-1", {"stock": 15}, "k1")
    [eid] = unknown_effects(g.ex, "P-1")
    with pytest.raises(LookupError):
        resolve_unknown_by_person(g.ex, eid, False, IDS.resolve("t-dana"))
    g.shop.products["P-1"]["stock"] = 14                    # a later read says otherwise
    assert [r["effect"] for r in g.resolve()["happened"]] == [eid]


def test_a_reply_that_cannot_tell_failure_is_not_run_when_it_did_not_happen(tmp_path):
    g = Gate(tmp_path, d=domain(reply_without_ok))
    g.lose("retire", acts=False)
    g.call("retire", product="P-1")
    g.back()
    assert len(g.resolve()["did_not_happen"]) == 1
    assert g.ex.state("P-1")["stage"] != "retired"


def two_calls(raw):
    raw["actions"]["set_stock"]["effects"].insert(
        0, {"call": "mcp:retire", "with": {"product": "target.id"}, "reply": "stocked"})


def two_call_gate(tmp_path):
    t = tools(load=None)
    t["retire"] = {"action": "set_stock", "target": "product",
                   "read_back": {"tool": "get_product", "done": "answer.stage == 'retired'"}}
    g = Gate(tmp_path, d=domain(two_calls), tools_=t)
    g.lose("retire")
    g.call("set_stock", "k1", product="P-1", stock=12)
    g.back()
    return g


def test_a_call_that_waits_is_sent_once_the_first_is_settled(tmp_path):
    g = two_call_gate(tmp_path)
    r = g.resolve()
    assert [s["result"] for s in r["sent"]] == ["EffectSucceeded"]
    assert g.shop.acts == [("retire", "P-1"), ("set", "P-1", 12)]
    g.resolve()
    g.call("set_stock", "k1", product="P-1", stock=12)
    assert len(g.shop.acts) == 2


def test_a_call_that_waits_holds_the_object_until_it_is_sent_or_dropped(tmp_path):
    g = two_call_gate(tmp_path)
    [first] = unknown_effects(g.ex, "P-1")
    resolve_unknown_by_person(g.ex, first, True, IDS.resolve("t-dana"))     # opens no upstream: nothing is sent yet
    status, text = g.call("set_stock", "k2", product="P-1", stock=20)       # would overtake it
    assert status == "error" and "still has a call to send" in text and len(g.shop.acts) == 1
    waits = text.split("(")[1].split(")")[0]
    resolve_unknown_by_person(g.ex, waits, False, IDS.resolve("t-dana"))    # a person drops it
    g.call("set_stock", "k2", product="P-1", stock=20)
    assert ("set", "P-1", 12) not in g.shop.acts and ("set", "P-1", 20) in g.shop.acts


@pytest.mark.parametrize("happened", [True, False])
def test_a_person_can_close_a_call_whose_reply_the_declaration_dropped(tmp_path, happened):
    g = Gate(tmp_path)
    g.lose("set_stock")
    g.call("set_stock", product="P-1", stock=15)
    g.back()
    [eid] = unknown_effects(g.ex, "P-1")
    del g.ex.d.actions["stocked"]                           # a later version renamed it
    if happened:
        assert "no longer has the reply stocked" in g.resolve()["still_unknown"][0]["why"]
    resolve_unknown_by_person(g.ex, eid, happened, IDS.resolve("t-dana"))
    assert unknown_effects(g.ex, "P-1") == []


def held_reaction(tmp_path, edit=pays_and_restocks):
    g = Gate(tmp_path, d=domain(edit))
    g.lose("get_product", acts=False)
    assert g.ex.submit("t-dana", "pay", "O-1", {}, "p1").ok
    return g


def test_a_held_reaction_whose_reason_is_gone_is_dropped(tmp_path):
    def refundable(raw):
        pays_and_restocks(raw)
        raw["actions"]["refund"] = {"description": "Undo it.", "actor": ["support"], "target": "Order",
                                    "effects": [{"set": {"target.paid": "false"}}]}
    g = held_reaction(tmp_path, refundable)
    g.back()
    assert g.ex.submit("t-dana", "refund", "O-1", {}, "r1").ok
    assert [r["status"] for r in g.ex.retry_held()] == ["dropped"] and g.shop.acts == []
    assert g.ex.submit("t-dana", "pay", "O-1", {}, "p2").ok     # paid again: once, for this payment
    g.ex.retry_held()
    assert g.shop.acts == [("set", "P-1", 15)]


def test_a_reaction_held_on_an_object_the_gate_has_not_seen_still_runs(tmp_path):
    def unseen(raw):
        pays_and_restocks(raw)
        raw["world"]["fixtures"][-1]["Order"]["product"] = "P-7"
    g = held_reaction(tmp_path, unseen)
    g.shop.products["P-7"] = {"stage": "live", "stock": 1}
    g.back()
    g.ex.tick()
    assert g.shop.acts == [("set", "P-7", 15)]


def test_a_process_without_the_upstream_leaves_a_held_reaction_alone(tmp_path):
    g = held_reaction(tmp_path)
    g.back()
    other = Execution(g.d, g.ex.store, IDS)                 # `toprope-run tick` on the same store
    assert other.tick() == []
    g.ex.tick()
    assert g.shop.acts == [("set", "P-1", 15)]


def test_a_reaction_the_reply_set_off_survives_a_stop(tmp_path):
    def logs(raw):
        raw["objects"]["Log"] = {"description": "A log.", "properties": {"seen": {"type": "boolean"}}}
        raw["links"] = {"log": {"from": "Product", "to": "Log", "cardinality": "many-to-one"}}
        raw["actions"]["note"] = {"description": "Note it.", "actor": ["system"], "target": "Log",
                                  "effects": [{"set": {"target.seen": "true"}}]}
        raw["reactions"] = {"noted": {"on": "Product", "when": "new.stage == 'retired'", "do": "note", "to": "log"}}
        raw["world"]["fixtures"][0]["Product"]["log"] = "L-1"
        raw["world"]["fixtures"].insert(0, {"Log": {"id": "L-1", "seen": False}})
    g = Gate(tmp_path, d=domain(logs))
    react, g.ex._react = g.ex._react, lambda out: (_ for _ in ()).throw(KeyboardInterrupt()) if any(
        e.causation and e.kind == "domain" for e in out.events) else None
    with pytest.raises(KeyboardInterrupt):                  # stops after the reply is applied, before its reaction
        g.ex.submit("t-dana", "retire", "P-1", {}, "k1")
    g.ex._react = react
    assert g.ex.state("L-1")["seen"] is False
    g.resolve()
    assert g.ex.state("L-1")["seen"] is True


def test_a_page_of_text_is_not_an_answer(tmp_path):
    t = tools(read_back={"tool": "get_product", "done": "exists(answer.stock)"})
    g = Gate(tmp_path, tools_=t)
    g.lose("set_stock")
    g.call("set_stock", product="P-1", stock=15)

    class Text:
        is_error, structured_content, content = False, {"result": "Down for maintenance"}, []
    g.up.call = lambda tool, args: Text()
    r = g.resolve()
    assert r["did_not_happen"] == [] and "answered with text" in r["still_unknown"][0]["why"]


def test_a_call_a_replys_reaction_makes_is_sent(tmp_path):
    def follows(raw):
        raw["links"] = {"twin": {"from": "Product", "to": "Product", "cardinality": "many-to-one"}}
        raw["world"]["fixtures"] = [{"Product": {"id": "P-2", "stage": "live", "stock": 1}},
                                    {"Product": {"id": "P-1", "stage": "live", "stock": 10, "twin": "P-2"}}]
        raw["reactions"] = {"both": {"on": "Product", "when": "new.stage == 'retired'", "do": "restock", "to": "twin"}}
    g = Gate(tmp_path, d=domain(follows))
    g.shop.products["P-2"] = {"stage": "live", "stock": 1}
    assert g.call("retire", product="P-1")[0] == "ok"
    assert g.shop.acts == [("retire", "P-1"), ("set", "P-2", 15)]


# -- a lost answer is looked for by the proxy itself (ADR-0074 §2) ------------------------------------------
def lost(tmp_path, monkeypatch, settle_after=None, **lose):
    rb = {"tool": "get_product", "done": "answer.stock == params.stock", **({"settle_after": settle_after} if settle_after else {})}
    g, g.slept = Gate(tmp_path, tools_=tools(read_back=rb)), []
    assert g.problems == []
    monkeypatch.setattr(proxy.time, "sleep", lambda s: (g.slept.append(s), setattr(g, "later", s)))
    g.later, clock = 0, g.ex.clock
    g.ex.clock = lambda: clock() + timedelta(seconds=g.later)
    g.lose("set_stock", **lose)
    return g


def test_a_call_that_worked_without_an_answer_is_answered_from_the_read_back(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch, reads=True)
    assert g.call("set_stock", product="P-1", stock=15)[0] == "ok"
    assert g.shop.acts == [("set", "P-1", 15)] and unknown_effects(g.ex, "P-1") == [] and g.slept == []


def test_asking_again_reads_it_back_once_the_server_answers(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch)
    status, text = g.call("set_stock", product="P-1", stock=15)
    assert status == "error" and "ask again in a moment with the same key" in text
    g.back()
    assert g.call("set_stock", product="P-1", stock=15)[0] == "ok"                   # the same key: nothing is sent twice
    assert g.call("set_stock", product="P-1", stock=9)[0] == "ok"                    # and nothing holds the next one
    assert g.shop.acts == [("set", "P-1", 15), ("set", "P-1", 9)]


def test_not_yet_is_not_never(tmp_path, monkeypatch):
    """The server may still be working on it. Without `settle_after`, asking again does not call it off."""
    g = lost(tmp_path, monkeypatch, acts=False)
    g.call("set_stock", product="P-1", stock=15)
    g.back()
    status, text = g.call("set_stock", "k2", product="P-1", stock=15)
    assert status == "error" and "may have happened" in text and g.shop.acts == []
    g.shop.products["P-1"]["stock"] = 15                                             # and here it lands
    assert g.call("set_stock", product="P-1", stock=15)[0] == "ok" and g.shop.acts == []


def test_a_short_settle_after_is_waited_for_and_then_it_did_not_happen(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch, "5s", acts=False, reads=True)
    status, text = g.call("set_stock", product="P-1", stock=15)
    assert status == "error" and "did not happen" in text and "new `idempotency_key`" in text
    assert g.slept == [5] and unknown_effects(g.ex, "P-1") == []
    g.back()
    assert g.call("set_stock", "k2", product="P-1", stock=15)[0] == "ok" and g.shop.acts == [("set", "P-1", 15)]


def test_a_change_that_lands_while_it_waits_is_found(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch, "5s", acts=False, reads=True)
    monkeypatch.setattr(proxy.time, "sleep", lambda s: g.shop.products["P-1"].update(stock=15))
    assert g.call("set_stock", product="P-1", stock=15)[0] == "ok" and unknown_effects(g.ex, "P-1") == []


def test_a_long_settle_after_is_not_waited_for_and_holds_resolve_too(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch, "1m", acts=False, reads=True)
    g.call("set_stock", product="P-1", stock=15)
    g.back()
    assert g.slept == [] and "may take 1m after" in g.resolve()["still_unknown"][0]["why"]
    g.later = 61
    assert g.call("set_stock", "k2", product="P-1", stock=15)[0] == "ok" and g.shop.acts == [("set", "P-1", 15)]


def test_a_call_the_proxy_died_in_waits_for_the_longest_answer_first(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch, "5s", acts=False, error=KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        g.ex.submit("t-dana", "set_stock", "P-1", {"stock": 15}, "proxy:k1")
    g.back()
    g.later = 60
    assert "120 s after it was sent" in g.resolve()["still_unknown"][0]["why"]
    g.later = 126
    assert len(g.resolve()["did_not_happen"]) == 1


def test_someone_elses_change_is_no_sign_that_it_did_not_happen(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch, "5s", acts=False)
    g.call("set_stock", product="P-1", stock=15)
    g.back()
    g.shop.products["P-1"]["stock"] = 3                                              # it landed, and then a sale? or not
    g.later = 10
    assert "neither as before" in g.resolve()["still_unknown"][0]["why"]


def test_what_held_before_the_call_proves_nothing_to_the_proxy(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch, acts=False, reads=True)
    status, _ = g.call("set_stock", product="P-1", stock=10)                         # it is 10 already
    assert status == "error" and len(unknown_effects(g.ex, "P-1")) == 1


def test_a_tick_reads_it_back(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch)
    g.call("set_stock", product="P-1", stock=15)
    g.back()
    Ticker(g.ex, 60).once()
    assert unknown_effects(g.ex, "P-1") == [] and g.shop.acts == [("set", "P-1", 15)]


def test_the_store_is_let_go_while_it_waits(tmp_path, monkeypatch):
    from toprope.proxy import StoreLock, one_call
    path = f"sqlite:{tmp_path / 's.db'}"
    g = Gate(tmp_path, tools_=tools(read_back={"tool": "get_product", "done": "answer.stock == params.stock", "settle_after": "5s"}),
             store=path)
    g.lose("set_stock", acts=False, reads=True)
    other, got, during = StoreLock(path), [], []

    def person():
        with other.gate() as gate:                                                   # a person's decision can go on,
            got.append(gate.hold("P-1"))                                             # but not on this object

    def sleep(_):
        t = threading.Thread(target=person, daemon=True)                             # fail, do not hang
        t.start()
        t.join(5)
        during.extend(got)
    monkeypatch.setattr(proxy.time, "sleep", sleep)
    with one_call(g.ex, StoreLock(path)) as ex:
        ex.submit("t-dana", "set_stock", "P-1", {"stock": 15}, "proxy:k1")
    assert during == [False]


# without the object as it was before, nothing shows that a call did not happen
def test_settle_after_needs_the_object_read_before_the_call(tmp_path):
    rb = {"tool": "get_product", "done": "answer.stock == params.stock", "settle_after": "5s"}
    t = tools(read_back=rb)
    del t["set_stock"]["load"]
    t["create_product"]["read_back"] = rb
    out = " | ".join(Gate(tmp_path, tools_=t).problems)
    assert "tool set_stock: read_back has settle_after, but the object is not read before" in out and "add `load: get_product`" in out
    assert "tool create_product: read_back has settle_after" in out


def acts_then_sells(g, tool="set_stock"):
    """The call works, its answer is lost, and one is sold before anyone looks."""
    def call(name, args):
        out = g.real(name, args)
        if name == tool and args["product"] == "P-1":
            g.shop.products["P-1"]["stock"] = 14
            raise TimeoutError("no answer")
        return out
    g.up.call = call


def settling(tmp_path, monkeypatch, edit=None, shop=None, retire=None, done="answer.stock == params.stock"):
    t = tools(read_back={"tool": "get_product", "done": done, "settle_after": "5s"})
    if retire:
        t["retire"]["action"] = retire
    g = Gate(tmp_path, shop, domain(edit), t)
    assert g.problems == []
    now = [timedelta(0)]
    clock = g.ex.clock
    g.ex.clock = lambda: clock() + now[0]
    monkeypatch.setattr(proxy.time, "sleep", lambda s: now.__setitem__(0, now[0] + timedelta(seconds=s)))
    return g


def second_call(raw):
    raw["actions"]["set_stock"]["effects"] = [*raw["actions"]["retire"]["effects"], *raw["actions"]["set_stock"]["effects"]]
    raw["transitions"]["Product"]["matrix"]["live"]["retired"] = "live"


def with_a_reaction(raw):
    raw["links"] = {"peer": {"from": "Product", "to": "Product", "cardinality": "many-to-one"}}
    raw["objects"]["Product"]["properties"]["n"] = {"type": "integer", "optional": True}
    raw["actions"]["set_stock"]["effects"].insert(0, {"set": {"target.n": "params.stock"}})
    raw["reactions"] = {"f": {"on": "Product", "when": "target.n == 15", "do": "restock", "to": "referrers('peer')"}}
    raw["world"]["fixtures"].append({"Product": {"id": "P-2", "stage": "live", "stock": 10, "peer": "P-1"}})


@pytest.mark.parametrize("edit, retire", [(second_call, "set_stock"), (with_a_reaction, None)])
def test_a_call_whose_object_was_not_recorded_before_is_never_called_off(tmp_path, monkeypatch, edit, retire):
    shop = Shop()
    shop.products["P-2"] = {"stage": "live", "stock": 10}
    g = settling(tmp_path, monkeypatch, edit, shop, retire)
    acts_then_sells(g)
    status, text = g.call("set_stock", "k1", product="P-1", stock=15)
    assert status == "error" and "did not happen" not in text and "again in a moment" not in text
    [eid] = unknown_effects(g.ex, "P-1")
    g.back()
    assert "was not recorded" in g.resolve()["still_unknown"][0]["why"] and unknown_effects(g.ex, "P-1") == [eid]
    assert g.call("set_stock", "k2", product="P-1", stock=15)[0] == "error" and g.shop.acts.count(("set", "P-1", 15)) == 1


@pytest.mark.parametrize("done", ["exists(answer.receipt)", "answer.hold == null"])
def test_an_error_sent_as_data_settles_nothing(tmp_path, monkeypatch, done):
    from types import SimpleNamespace
    g = settling(tmp_path, monkeypatch, done=done)
    g.shop.products["P-1"]["hold"] = True
    lost = []

    def call(name, args):
        if name == "set_stock":
            lost.append(g.real(name, args))
            raise TimeoutError("no answer")
        return SimpleNamespace(structured_content={"error": "try later"}, is_error=False) if lost else g.real(name, args)
    g.up.call = call
    assert g.call("set_stock", product="P-1", stock=15)[0] == "error"
    assert len(unknown_effects(g.ex, "P-1")) == 1


# what looking changes for the agent and for others
def test_a_new_key_for_the_call_just_found_to_have_worked_is_asked_about_once(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch)
    g.call("set_stock", "k1", product="P-1", stock=15)
    g.back()
    status, text = g.call("set_stock", "k2", product="P-1", stock=15)
    assert status == "error" and "showed that it worked" in text and len(g.shop.acts) == 1
    assert g.call("set_stock", "k2", product="P-1", stock=15)[0] == "ok" and len(g.shop.acts) == 2        # it is wanted


def test_the_agent_hears_of_it_whoever_settled_the_call(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch)
    g.call("set_stock", "k1", product="P-1", stock=15)
    g.back()
    Ticker(g.ex, 60).once()
    status, text = g.call("set_stock", "k2", product="P-1", stock=15)
    assert status == "error" and "showed that it worked" in text and len(g.shop.acts) == 1


def test_one_that_was_answered_is_a_new_change_under_a_new_key(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch, reads=True)
    assert g.call("set_stock", "k1", product="P-1", stock=15)[0] == "ok"             # from the read-back
    g.back()
    assert g.call("set_stock", "k2", product="P-1", stock=15)[0] == "ok" and len(g.shop.acts) == 2


@pytest.mark.parametrize("who, stock, told, acts", [
    ("t-dana", 15, True, 1), ("t-dana", 16, False, 2), ("t-sam", 15, False, 1)])  # sam's grant does not cover it: the gate says that
def test_it_is_the_same_callers_same_request(tmp_path, monkeypatch, who, stock, told, acts):
    def derived(raw):                                                                # 15 asks the server for 16
        raw["actions"]["set_stock"]["effects"][0]["with"]["stock"] = "params.stock + 1"
    t = tools(read_back={"tool": "get_product", "done": "answer.stock == params.stock"})
    g = Gate(tmp_path, d=domain(derived), tools_=t)
    g.lose("set_stock")
    g.call("set_stock", "k1", product="P-1", stock=15)
    g.back()
    g.server = build_proxy(g.ex, g.b, g.up, lambda: who)
    _, text = g.call("set_stock", "k2", product="P-1", stock=stock)
    assert ("showed that it worked" in str(text)) is told and len(g.shop.acts) == acts, text


@pytest.mark.parametrize("acts", [True, False])
def test_a_reaction_held_behind_the_call_is_taken_once_it_is_settled(tmp_path, acts):
    def two(raw):                                                      # P-2 follows P-1, but not while its own peer's call is open
        with_a_reaction(raw)
        raw["links"]["other"] = {"from": "Product", "to": "Product", "cardinality": "many-to-one"}
        raw["actions"]["restock"]["preconditions"] = [{"id": "x", "check": "target.other.stock != 0", "reason": "It is empty."}]
        raw["world"]["fixtures"][-1]["Product"]["other"] = "P-3"
        raw["world"]["fixtures"].append({"Product": {"id": "P-3", "stage": "live", "stock": 10}})
    shop = Shop()
    shop.products |= {p: {"stage": "live", "stock": 10} for p in ("P-2", "P-3")}
    g = Gate(tmp_path, shop, domain(two), tools(read_back={
        "tool": "get_product", "done": "answer.stock == params.stock", "settle_after": "0s"}))
    g.lose("set_stock", acts=acts)
    g.call("set_stock", product="P-3", stock=12)

    def half(name, args):
        if args.get("product") == "P-3":
            raise ConnectionError("the server cannot be reached")
        return g.real(name, args)
    g.up.call = half
    assert g.call("set_stock", product="P-1", stock=15)[0] == "ok" and ("set", "P-2", 15) not in g.shop.acts
    g.back()
    assert g.call("set_stock", product="P-3", stock=9)[0] == "ok"      # settles the first one, and nobody runs --resolve
    assert ("set", "P-2", 15) in g.shop.acts


def test_a_look_waits_ten_seconds_for_a_server_that_hangs_and_does_not_look_twice(tmp_path, monkeypatch):
    g = lost(tmp_path, monkeypatch, "5s", acts=False)
    g.back()
    waits = []

    def _run(self, coro, timeout=None):
        coro.close()
        waits.append(timeout)
        raise TimeoutError("no answer")
    seen = proxy._find_out

    def hangs(*a, **k):                                                # from the read-back on, nothing answers
        monkeypatch.setattr(Upstream, "_run", _run)
        return seen(*a, **k)
    monkeypatch.setattr(proxy, "_find_out", hangs)
    del g.up.call
    real = Upstream.call

    def call(self, tool, args):
        if tool == "set_stock":
            raise TimeoutError("no answer")
        return real(self, tool, args)
    monkeypatch.setattr(Upstream, "call", call)
    assert g.call("set_stock", product="P-1", stock=15)[0] == "error"
    assert waits == [10.0] and g.slept == []


def test_a_shorter_wait_is_for_the_look_alone(tmp_path):
    from toprope.proxy import StoreLock, _Away
    g = Gate(tmp_path)
    with StoreLock(f"sqlite:{tmp_path / 's.db'}").gate() as gate:
        away = _Away(g.up, gate)
        assert (g.up.within(10).wait, away.within(10)._upstream.wait) == (10, 10)
        assert g.up.wait == away._upstream.wait == 120              # the calls that act keep theirs


def test_a_read_that_shows_nothing_it_showed_before_does_not_say_that_it_worked(tmp_path):
    g = Gate(tmp_path)
    tb = g.b.tools["set_stock"]
    tb.read_back = {"tool": "get_product", "done": "answer.hold == null"}
    from toprope.types import Event
    g.ex.store.append("effect:e", 0, [Event("EffectSent", "effect:e", "Product", g.ex.clock(), None,
                                            {"before": {"hold": True}, "shows": ["hold"]}, kind="handoff")])
    assert "may be an error" in proxy._server_says(g.ex, tb, "e", True, {"error": "later"}, g.ex.clock(), {}, False, True)
    assert proxy._server_says(g.ex, tb, "e", True, {"error": "later"}, g.ex.clock(), {}, False, False) is True


def test_a_reaction_held_while_the_call_waits_is_taken_after_it(tmp_path, monkeypatch):
    """The read-back inside the call settles it, and what it set off meanwhile is not left behind."""
    g = settling(tmp_path, monkeypatch)
    g.lose("set_stock", acts=False, reads=True)
    taken = []
    monkeypatch.setattr(g.ex, "retry_held", lambda only=None: taken.append(only) or [])
    g.call("set_stock", product="P-1", stock=15)
    assert taken == [None]


def test_a_refused_reply_is_not_waited_for(tmp_path, monkeypatch):
    def refuses(raw):
        raw["actions"]["stocked"]["preconditions"] = [{"id": "no", "check": "target.stock > 100", "reason": "No."}]
    g = settling(tmp_path, monkeypatch, refuses)
    slept = []
    monkeypatch.setattr(proxy.time, "sleep", slept.append)
    g.lose("set_stock", reads=True)
    status, text = g.call("set_stock", product="P-1", stock=15)
    assert status == "error" and "its outcome is known, but stocked was refused" in text and slept == []


def test_what_the_proxy_settles_by_itself_is_in_the_audit_log(tmp_path, monkeypatch):
    import json
    g = lost(tmp_path, monkeypatch)
    log = tmp_path / "audit.jsonl"
    g.server = build_proxy(g.ex, g.b, g.up, lambda: "t-dana", audit=log)
    g.call("set_stock", product="P-1", stock=15)
    g.back()
    g.call("set_stock", product="P-1", stock=15)
    g.lose("set_stock", reads=True)
    g.call("set_stock", product="P-1", stock=12)
    assert [x["happened"] for x in map(json.loads, log.read_text().splitlines()) if "read_back" in x] == [True, True]


@pytest.mark.parametrize("listed, there", [("P-7", True), (["P-1", "P-7"], True), (["P-7", "P-1"], False)])
def test_a_reaction_reaches_an_object_the_gate_has_yet_to_read(tmp_path, listed, there):
    """The action reads its object from the server first, so one not recorded here is not out of reach (ADR-0078)."""
    def edit(raw):
        pays_and_restocks(raw)
        raw["links"]["product"]["cardinality"] = "many-to-many" if isinstance(listed, list) else "many-to-one"
        raw["world"]["fixtures"][-1]["Order"]["product"] = listed
    g = Gate(tmp_path, d=domain(edit))
    if there:
        g.shop.products["P-7"] = dict(g.shop.products["P-1"], id="P-7")
    assert g.ex.lookup("P-7") is None and g.ex.submit("t-dana", "pay", "O-1", {}, "p1").ok
    wanted = [p for p in ([listed] if isinstance(listed, str) else listed) if there or p == "P-1"]
    assert [a[1] for a in g.shop.acts] == wanted
    assert not [a for a in g.ex.attempts("O-1") if a.type == "ReactionUnreached"]
    assert bool([a for a in g.ex.attempts("O-1") if a.type == "ReactionHeld"]) is not there     # tried again later


def test_an_operation_reaches_an_object_the_gate_has_yet_to_read(tmp_path):
    def edit(raw):
        pays_and_restocks(raw)
        del raw["reactions"]
        raw["operations"] = {"refill": {"description": "Refill.", "actor": ["support"],
                                        "params": {"order": {"ref": "Order"}, "products": {"ref": "Product", "many": True}},
                                        "steps": [{"do": "restock", "for_each": "params.products", "from": "params.order", "target": "item"}]}}
    g = Gate(tmp_path, d=domain(edit))
    g.shop.products["P-7"] = dict(g.shop.products["P-1"], id="P-7")
    out = g.ex.run_operation("t-dana", "refill", {"order": "O-1", "products": ["P-1", "P-7"]}, "r1")
    assert [o["status"] for o in out] == ["ok", "ok"] and [a[1] for a in g.shop.acts] == ["P-1", "P-7"]
