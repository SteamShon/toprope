"""One request for many calls, each decided and sent by itself (ADR-0075)."""
import asyncio
import json
import threading

import pytest
import yaml
from mcp import Client

from toprope import proxy
from toprope.exec import Execution
from toprope.proxy import Binding, StoreLock, UpstreamServices, build_proxy
from toprope.store import open_store

from test_proxy_calls import IDS, Gate, Shop, _no_leftover_tools, domain, tools  # noqa: F401  (a fixture)

FEW, HELD, LIMIT = "At most 100 of a product.", "A frozen product is left alone.", "At most 2 products may be empty."
P = [f"P-{i}" for i in range(1, 7)]


def rules(raw):
    """A rule on the params, one on the object, one over several objects, and one by stage."""
    raw["objects"]["Product"]["properties"]["frozen"] = {"type": "boolean"}
    raw["objects"]["Store"] = {"description": "A store.", "properties": {"name": {"type": "string"}}}
    raw["links"] = {"store": {"from": "Product", "to": "Store", "cardinality": "many-to-one"},
                    "products": {"from": "Store", "to": "Product", "cardinality": "many-to-many"}}
    raw["actions"]["set_stock"]["preconditions"] = [
        {"id": "few", "check": "params.stock <= 100", "reason": FEW},
        {"id": "frozen", "check": "target.frozen == false", "reason": HELD},
        {"id": "empty", "check": "params.stock > 0 or count(target.store.products, p, p.stock == 0) < 2", "reason": LIMIT}]
    raw["actions"]["set_stock"]["effects"].insert(0, {"set": {"target.stock": "params.stock"}})
    raw["world"]["fixtures"] = [{"Store": {"id": "S-1", "name": "Main", "products": P}}] + [
        {"Product": {"id": i, "stage": "retired" if i == "P-6" else "live", "stock": 10, "frozen": i == "P-5", "store": "S-1"}}
        for i in P]


def gate(tmp_path, *, edit=rules, store="memory", **set_stock):
    shop = Shop()
    shop.products = {i: {"stage": "retired" if i == "P-6" else "live", "stock": 10} for i in P}
    g = Gate(tmp_path, shop, domain(edit), tools(batch=True, **set_stock), store=store)
    assert g.problems == []
    return g


def many(g, *calls, key=None):
    """`(product, stock)` for each; what the agent is told, by list, as places in the request."""
    status, got = g.call("set_stock_batch", key=key, calls=[{"product": p, "stock": n} for p, n in calls])
    assert status == "ok", got
    return got


def names(got, kind):
    return [e["product"] for e in got[kind]] if kind == "done" else [p for e in got[kind] for p in e["product"]]


ASKED = [("P-1", 0), ("P-2", 500), ("P-3", 0), ("P-4", 0), ("P-5", 3), ("P-6", 3), ("P-2", 20)]


def test_a_product_the_gate_has_not_recorded_does_not_make_room(tmp_path):
    def missing(raw):
        rules(raw)
        raw["world"]["fixtures"] = [f for f in raw["world"]["fixtures"] if f.get("Product", {}).get("id") != "P-2"]
    g = gate(tmp_path, edit=missing)
    g.shop.products["P-2"]["stock"] = g.shop.products["P-3"]["stock"] = 0       # two are empty; the gate knows of neither
    status, says = g.call("set_stock", product="P-1", stock=0)
    assert status == "error" and LIMIT in says and "(P-2)" in says and g.shop.acts == []
    assert many(g, ("P-1", 0), ("P-4", 5))["done"] == [{"product": "P-4", "receipt": "R-1"}]      # what does not need it goes on


def test_each_call_is_decided_as_it_would_be_alone(tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    one, all_ = gate(tmp_path / "a"), gate(tmp_path / "b")
    alone = [one.call("set_stock", product=p, stock=n) for p, n in ASKED]
    got = many(all_, *ASKED)
    assert all_.shop.acts == one.shop.acts == [("set", "P-1", 0), ("set", "P-3", 0), ("set", "P-2", 20)]
    assert [all_.ex.state(p) for p in P] == [one.ex.state(p) for p in P]
    assert [s for s, _ in alone].count("ok") == len(got["done"]) == 3
    assert got["refused"] == [{"why": FEW, "product": ["P-2"], "place": [2]}, {"why": LIMIT, "product": ["P-4"]},
                              {"why": HELD, "product": ["P-5"]}, {"why": "It is retired.", "product": ["P-6"]}]
    for e in got["refused"]:                                         # the same reason as alone, without its fix
        assert e["why"] in alone[(e.get("place") or [ASKED.index(next(a for a in ASKED if a[0] == e["product"][0])) + 1])[0] - 1][1]
    assert got["done"] == [{"product": "P-1", "receipt": "R-1"}, {"product": "P-3", "receipt": "R-1"},
                           {"product": "P-2", "place": 7, "receipt": "R-1"}]
    assert got["failed"] == got["unknown"] == got["not_tried"] == []


def test_calls_refused_for_one_reason_are_told_it_once(tmp_path):
    got = many(gate(tmp_path), ("P-1", 200), ("P-2", 300), ("P-3", 400))
    assert got["refused"] == [{"why": FEW, "product": ["P-1", "P-2", "P-3"]}]


def test_the_same_list_again_sends_nothing_twice(tmp_path):
    g = gate(tmp_path)
    calls = [("P-1", 1), ("P-2", 2), ("P-1", 3), ("P-3", 1)]
    for key in (None, "monday"):
        g.shop.acts.clear()
        assert len(many(g, *calls, key=key)["done"]) == 4
        assert g.shop.acts == [("set", p, n) for p, n in calls]
        assert len(many(g, *calls, key=key)["done"]) == 4
        assert len(many(g, *reversed(calls), key=key)["done"]) == 4       # wherever a call is in the list
        assert len(g.shop.acts) == 4
    assert g.call("set_stock", product="P-2", stock=2)[0] == "ok" and len(g.shop.acts) == 4        # nor alone
    assert len(many(g, *calls, key="")["done"]) == 4 and len(g.shop.acts) == 4          # an empty key is none


def test_the_same_call_twice_needs_a_key_for_each_and_keeps_it_when_asked_again(tmp_path):
    """Counted by its place among equals, a call not tried yet would be taken for the one done before it."""
    g = gate(tmp_path)
    status, text = g.call("set_stock_batch", calls=[{"product": p, "stock": n} for p, n in [("P-1", 1), ("P-1", 3), ("P-1", 1)]])
    assert status == "error" and "calls 1 and 3 are the same call, or have the same key; nothing was sent" in text and g.shop.acts == []
    g.lose("set_stock")
    first, lose = g.up.call, True
    g.up.call = lambda n, a: first(n, a) if lose and a.get("product") == "P-2" else g.real(n, a)
    a, away, lost_, again = ({"product": "P-1", "stock": 1, "idempotency_key": "a"}, {"product": "P-1", "stock": 3},
                             {"product": "P-2", "stock": 2}, {"product": "P-1", "stock": 1, "idempotency_key": "b"})
    got = g.call("set_stock_batch", key="k", calls=[a, away, lost_, again])[1]
    assert got["not_tried"][0]["place"] == [4]
    lose = False
    assert names(g.call("set_stock_batch", key="k", calls=[again])[1], "done") == ["P-1"]
    assert g.shop.products["P-1"]["stock"] == 1
    assert names(g.call("set_stock_batch", key="k", calls=[a, away, lost_, again])[1], "done") == ["P-1", "P-1", "P-2", "P-1"]
    assert len(g.shop.acts) == 4
    g.shop.acts.clear()
    assert names(g.call("set_stock_batch", key="new", calls=[a, away, again])[1], "done") == ["P-1"] * 3
    assert len(g.shop.acts) == 3                                    # a new key for the request makes each call new
    c = {"product": "P-4", "stock": 7, "idempotency_key": "c"}      # without one, a call's own key is the one it has alone
    g.call("set_stock_batch", calls=[c])
    assert g.call("set_stock", key="c", product="P-4", stock=7)[0] == "ok" and len(g.shop.acts) == 4
    empty = {"product": "P-3", "stock": 1, "idempotency_key": ""}                     # an empty key is none
    assert "are the same call" in g.call("set_stock_batch", calls=[empty, {"product": "P-3", "stock": 1}])[1]


@pytest.mark.parametrize("one, two", [("x", "x"), (5, "5")])
def test_one_key_for_two_calls_on_an_object_sends_nothing(tmp_path, one, two):
    """The gate knows a call by its object and key: the second would be answered as the first."""
    g = gate(tmp_path)
    ask = [{"product": "P-1", "stock": 1, "idempotency_key": one}, {"product": "P-1", "stock": 3, "idempotency_key": two}]
    assert "calls 1 and 2" in g.call("set_stock_batch", calls=ask)[1] and g.shop.acts == []
    ask[1]["product"] = "P-2"                                        # on two objects they are two calls
    assert names(g.call("set_stock_batch", calls=ask)[1], "done") == ["P-1", "P-2"]


def test_a_store_that_fails_in_the_middle_does_not_lose_what_was_done(tmp_path):
    g = gate(tmp_path)
    real = g.ex.store.claimed

    def claimed(key):
        if key[2] == "P-2":
            raise OSError("database is locked")
        return real(key)
    g.ex.store.claimed = claimed
    got = many(g, ("P-1", 1), ("P-2", 2), ("P-3", 3))
    assert (names(got, "done"), names(got, "not_tried")) == (["P-1"], ["P-2", "P-3"]) and g.shop.acts == [("set", "P-1", 1)]


def test_a_caller_whose_token_ends_in_the_middle_is_still_told_what_was_done(tmp_path):
    g = gate(tmp_path)
    g.server = build_proxy(g.ex, g.b, g.up, lambda: "t-nobody" if g.shop.acts else "t-dana")
    got = many(g, ("P-1", 1), ("P-2", 2), ("P-3", 3))
    assert (names(got, "done"), names(got, "not_tried")) == (["P-1"], ["P-2", "P-3"])
    assert "Unknown or missing credentials" in got["not_tried"][0]["why"]


def test_what_asking_again_cannot_help_is_refused(tmp_path):
    g = gate(tmp_path)
    many(g, ("P-3", 1))
    g.shop.products["P-3"]["stage"] = "retired"                      # changed on the server, not through the gate
    got = many(g, ("P-404", 1), ("P-3", 2), ("P-1", 1))
    assert (names(got, "refused"), names(got, "done"), got["not_tried"]) == (["P-404", "P-3"], ["P-1"], [])


def test_it_stops_at_once_when_the_server_cannot_be_reached(tmp_path):
    g, asked = gate(tmp_path), []

    def call(name, args):
        asked.append(name)
        raise ConnectionError("the server cannot be reached")
    g.up.call = call
    got = many(g, *[(p, 1) for p in P[:4]])
    assert names(got, "not_tried") == P[:4] and len(got["not_tried"]) == 2 and len(asked) == 1


def test_a_call_that_stays_unknown_does_not_stop_the_list_each_time(tmp_path):
    g = gate(tmp_path)
    g.b.tools["set_stock"].read_back = None                          # only a person can settle it
    g.lose("set_stock")
    calls = [("P-1", 1), ("P-2", 2), ("P-3", 3)]
    assert names(many(g, *calls), "not_tried") == ["P-2", "P-3"]
    g.back()
    got = many(g, *calls)
    assert (names(got, "unknown"), names(got, "done")) == (["P-1"], ["P-2", "P-3"]) and len(g.shop.acts) == 3


def test_a_field_of_the_server_named_place_does_not_hide_which_call_it_was(tmp_path):
    g = gate(tmp_path)
    say = proxy.answer
    proxy.answer = lambda r: {**say(r), "place": 9} if "receipt" in say(r) else say(r)
    try:
        assert [e["place"] for e in many(g, ("P-1", 1), ("P-1", 2))["done"]] == [1, 2]
        assert [e["place"] for e in many(g, ("P-2", 1), ("P-3", 2))["done"]] == [1, 2]
    finally:
        proxy.answer = say


def test_it_stops_at_a_call_with_no_answer_and_the_rest_can_be_asked_again(tmp_path):
    g = gate(tmp_path)

    lost = []

    def call(name, args):                                            # the server still answers about the others
        if args.get("product") == "P-2" and (lost or name == "set_stock"):
            if not lost:
                lost.append(g.real(name, args))
            raise TimeoutError("no answer")
        return g.real(name, args)
    g.up.call = call
    calls = [("P-1", 1), ("P-2", 2), ("P-3", 3), ("P-4", 4)]
    got = many(g, *calls, key="k")
    assert (names(got, "done"), names(got, "unknown"), names(got, "not_tried")) == (["P-1"], ["P-2"], ["P-3", "P-4"])
    assert "may or may not have acted" in got["unknown"][0]["why"]
    assert g.shop.acts == [("set", "P-1", 1), ("set", "P-2", 2)]
    g.back()
    assert names(many(g, *calls, key="k"), "done") == P[:4]
    assert g.shop.acts == [("set", p, n) for p, n in calls]


def test_an_object_held_from_before_does_not_stop_the_others(tmp_path):
    g = gate(tmp_path)
    g.lose("set_stock")
    assert g.call("set_stock", product="P-1", stock=1)[0] == "error"
    real, down = g.real, lambda a: a.get("product") == "P-1"

    def call(name, args):
        if down(args):
            raise ConnectionError("the server cannot be reached")
        return real(name, args)
    g.up.call = call
    got = many(g, ("P-1", 2), ("P-2", 2))
    assert (names(got, "done"), names(got, "not_tried")) == (["P-2"], ["P-1"])
    assert g.shop.acts == [("set", "P-1", 1), ("set", "P-2", 2)]


def test_what_the_server_refuses_is_said_as_failed_and_the_rest_go_on(tmp_path):
    g = gate(tmp_path)

    def call(name, args):
        if name == "set_stock" and args["product"] == "P-1":
            return g.real("get_product", {"product": "P-404"})
        return g.real(name, args)
    g.up.call = call
    got = many(g, ("P-1", 1), ("P-2", 2))
    assert (names(got, "failed"), names(got, "done")) == (["P-1"], ["P-2"]) and "no such product" in got["failed"][0]["why"]


def test_no_call_starts_after_the_time_is_up(tmp_path, monkeypatch):
    g = gate(tmp_path)
    now = [0.0]
    monkeypatch.setattr(proxy.time, "monotonic", lambda: now[0])

    def call(name, args):
        if name == "set_stock":
            now[0] += 25
        return g.real(name, args)
    g.up.call = call
    got = many(g, *[(p, 1) for p in P[:4]])
    assert (names(got, "done"), names(got, "not_tried")) == (P[:3], ["P-4"]) and len(g.shop.acts) == 3


def test_a_proxy_that_dies_in_the_middle_sends_nothing_twice(tmp_path):
    g = gate(tmp_path, store=f"sqlite:{tmp_path / 'gate.db'}")
    g.lose("set_stock", error=KeyboardInterrupt)
    calls, first = [("P-1", 1), ("P-2", 2)], g.up.call
    g.up.call = lambda n, a: g.real(n, a) if a.get("product") == "P-1" else first(n, a)
    with pytest.raises(BaseException):                                # noqa: B017, PT011 - as the event loop passes it on
        many(g, *calls, key="k")
    g.back()
    many(g, *calls, key="k")
    assert g.shop.acts == [("set", "P-1", 1), ("set", "P-2", 2)]


def test_two_requests_at_once_keep_a_limit_over_objects(tmp_path):
    store = f"sqlite:{tmp_path / 'gate.db'}"
    g, out = gate(tmp_path, store=store), []

    def agent(products):
        ex = Execution(g.d, open_store(store), IDS, services=UpstreamServices(g.up))
        server = build_proxy(ex, g.b, g.up, lambda: "t-dana", lock=StoreLock(store))

        async def go():
            async with Client(server) as c:
                return (await c.call_tool("set_stock_batch", {"calls": [{"product": p, "stock": 0} for p in products]})).structured_content
        out.append(asyncio.run(go()))
    ts = [threading.Thread(target=agent, args=(x,)) for x in (["P-1", "P-2"], ["P-3", "P-4"])]
    [t.start() for t in ts], [t.join(60) for t in ts]
    assert len(g.shop.acts) == 2 == sum(len(o["done"]) for o in out)
    assert sorted(p for o in out for k in ("done", "refused") for p in names(o, k)) == P[:4]


@pytest.mark.parametrize("calls", [
    None, [], "P-1", [{"product": "P-1", "stock": i} for i in range(101)], [{"product": "P-1", "stock": 1}, "P-2"],
    [{"product": "P-1", "stock": 1}, {"product": "P-2"}], [{"product": "P-1", "stock": 1}, {"product": "P-2", "stock": None}],
    [{"product": "P-1", "stock": 1}, {"product": "P-2", "stock": 1, "force": True}]])
def test_a_list_that_cannot_be_read_sends_nothing(tmp_path, calls):
    g = gate(tmp_path)
    status, text = g.call("set_stock_batch", calls=calls)
    assert status == "error" and "nothing was sent" in text and "Fix:" in text and g.shop.acts == []


def test_a_caller_nobody_knows_is_told_so_once(tmp_path):
    g = gate(tmp_path)
    g.server = build_proxy(g.ex, g.b, g.up, lambda: "t-nobody")
    status, text = g.call("set_stock_batch", calls=[{"product": "P-1", "stock": 1}])
    assert status == "error" and "Unknown or missing credentials" in text and g.shop.acts == []


def test_a_refusal_shows_no_value(tmp_path):
    """Alone, a refusal says what the check read (ADR-0073 decides which of it); here only the reason is given."""
    g = gate(tmp_path)
    assert "now target.frozen is true" in g.call("set_stock", product="P-5", stock=1)[1]
    assert "now " not in json.dumps(many(g, ("P-5", 2), ("P-1", 200))["refused"])


# -- what is offered --------------------------------------------------------------------------------
def offered(g):
    async def go():
        async with Client(g.server) as c:
            return {t.name: t for t in (await c.list_tools()).tools}
    return asyncio.run(go())


def test_the_tool_is_offered_only_where_the_binding_says_so_and_tells_the_rules(tmp_path):
    ts = offered(gate(tmp_path))
    assert [n for n in ts if n.endswith("_batch")] == ["set_stock_batch"]
    t, one = ts["set_stock_batch"], ts["set_stock"]
    for reason in (FEW, HELD, LIMIT, "It is retired."):
        assert "a refused or failed call again" in t.input_schema["properties"]["idempotency_key"]["description"]
        assert reason in t.description and reason not in (one.description or "")
    assert t.input_schema["required"] == ["calls"]
    item = t.input_schema["properties"]["calls"]["items"]
    assert set(item["properties"]) == {"product", "stock", "idempotency_key"} and set(item["required"]) == {"product", "stock"}


def test_it_says_when_only_a_person_can(tmp_path):
    def human(raw):
        rules(raw)
        raw["actions"]["set_stock"]["requires"] = "human"
    assert "Only a person can do this" in offered(gate(tmp_path, edit=human))["set_stock_batch"].description


@pytest.mark.parametrize("edit, says", [
    (lambda t: t["get_product"].update(batch=True), "it only reads"),
    (lambda t: t["set_stock"].update(batch=True), "a tool named set_stock_batch of its own")])
def test_a_tool_that_cannot_have_one_is_refused(tmp_path, edit, says):
    shop, t = Shop(), tools()
    if "own" in says:
        shop.m.tool(name="set_stock_batch")(lambda: {})
    edit(t)
    assert any(says in p and "Fix:" in p for p in Gate(tmp_path, shop, tools_=t).problems)


def test_a_screen_cannot_have_one(tmp_path):
    from toprope.proxy import check
    f = tmp_path / "s.yaml"
    f.write_text(yaml.safe_dump({"upstream": {"command": ["x"], "screen": True}, "tools": tools(batch=True)}))
    assert any("works a screen" in p for p in check(domain(), Binding.load(f)))


def test_batch_is_true_or_false(tmp_path):
    f = tmp_path / "w.yaml"
    f.write_text(yaml.safe_dump({"upstream": {"command": ["x"]}, "tools": tools(batch="yes")}))
    with pytest.raises(SystemExit, match="is not true or false"):
        Binding.load(f)
