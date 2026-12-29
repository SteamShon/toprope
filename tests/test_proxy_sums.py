"""A total holds what was changed on the server too: links are read from it, a rule asks for every object that
points at another, and the list is read whole before a call whose rules add it up (ADR-0077 §3)."""
import json
import threading

import pytest
import yaml

from mcp.server.mcpserver.exceptions import ToolError

from toprope.harness import run_harness
from toprope.proxy import Binding, build_proxy, cautions, check, lists, record_from_server, sync

from test_proxy_calls import Gate, Shop, _no_leftover_tools, domain, tools  # noqa: F401  (a fixture)

ROOM = "A store holds at most 30."
ALL = "sum(referrers('store', target.store), p, p.stock, p.id != target.id)"
SPEC = {"list": "list_products", "id": "id", "before_sums": True}


def rules(raw, total=ALL):
    raw["objects"]["Store"] = {"description": "A store.", "properties": {"name": {"type": "string"}}}
    raw["links"] = {"store": {"from": "Product", "to": "Store", "cardinality": "many-to-one"},
                    "products": {"from": "Store", "to": "Product", "cardinality": "one-to-many"}}
    raw["actions"]["set_stock"]["preconditions"] = [{"id": "room", "reason": ROOM, "check": f"{total} + params.stock <= 30"}]
    raw["actions"]["set_stock"]["effects"].insert(0, {"set": {"target.stock": "params.stock"}})
    raw["world"]["fixtures"] = [{"Store": {"id": s, "name": s, "products": ["P-1", "P-2"] if s == "S-1" else []}} for s in ("S-1", "S-2")] + [
        {"Product": {"id": i, "stage": "live", "stock": 10, "store": "S-1"}} for i in ("P-1", "P-2")]


def gate(tmp_path, spec=SPEC, edit=rules, products=None, **set_stock):
    shop = Shop()
    shop.products = products or {i: {"stage": "live", "stock": 10, "store": "S-1"} for i in ("P-1", "P-2")}
    shop.lists, shop.meanwhile, real = 0, [], shop.m._tool_manager._tools["list_products"].fn
    shop.m._tool_manager._tools.pop("list_products")

    @shop.m.tool(annotations={"readOnlyHint": True})
    def list_products() -> dict:
        shop.lists += 1
        out = real()
        if shop.meanwhile:
            shop.meanwhile.pop(0)()
        return out
    g = Gate(tmp_path, shop, domain(edit), tools(batch=True, **set_stock))
    f = tmp_path / "b.yaml"
    raw = yaml.safe_load(f.read_text())
    raw["sync"] = {"Product": spec}
    f.write_text(yaml.safe_dump(raw))
    g.b, g.shop = Binding.load(f), shop
    assert lists.tool_problems(g.b.sync, g.b.tools, g.up.tools()) + check(g.d, g.b, confirmation=False) == []
    g.server = build_proxy(g.ex, g.b, g.up, lambda: "t-dana")
    return g


def test_a_link_the_server_names_by_id_is_recorded_and_anything_else_there_is_left(tmp_path):
    ex = gate(tmp_path).ex

    def store_of(v):
        r = record_from_server(ex, "Product", "P-9", {"stage": "live", "stock": 1, **({} if v == "-" else {"store": v})}, "x")
        return ex.state("P-9").get("store"), r["left"]
    assert store_of("S-1") == ("S-1", []) and store_of("-") == ("S-1", [])
    for v in ("Main Street", {"id": "S-2"}, "", True, 7, "P-1"):                      # a name, a shape, no store recorded here
        assert store_of(v) == ("S-1", ["store"])
    assert store_of("S-2") == ("S-2", []) and store_of(None) == (None, [])
    record_from_server(ex, "Store", "S-1", {"products": ["P-1"]}, "x")               # it may be the first of many
    assert ex.state("S-1")["products"] == ["P-1", "P-2"]


def test_sync_records_a_link_to_what_it_reads_later(tmp_path):
    g = gate(tmp_path)
    g.shop.products["P-3"] = {"stage": "live", "stock": 5, "store": "S-9"}

    @g.shop.m.tool(annotations={"readOnlyHint": True})
    def list_stores() -> dict:
        return {"items": [{"id": "S-9", "name": "New"}]}
    g.b.sync["Store"] = {"list": "list_stores", "id": "id"}
    r = sync(g.ex, g.b, g.up)
    assert g.ex.state("P-3")["store"] == "S-9" and r["loaded"] == ["P-3", "S-9"] and r["refreshed"] == []


def test_a_product_made_or_changed_in_the_console_counts(tmp_path):
    g = gate(tmp_path)
    assert g.call("set_stock", product="P-1", stock=20)[0] == "ok"                     # 20 + 10
    g.shop.products["P-3"] = {"stage": "live", "stock": 5, "store": "S-1"}
    status, said = g.call("set_stock", product="P-1", stock=19)
    assert status == "error" and ROOM in said and g.shop.acts == [("set", "P-1", 20)]
    assert g.call("set_stock", product="P-1", stock=15)[0] == "ok"                     # 15 + 10 + 5
    g.shop.products["P-2"]["stock"] = 11
    assert g.call("set_stock", product="P-1", stock=15, idempotency_key="k")[0] == "error"
    g.shop.products["P-3"]["store"] = "S-2"                                            # moved to another store
    status, said = g.call("set_stock", product="P-1", stock=19, idempotency_key="k2")
    assert status == "ok", said


def test_without_it_the_gate_adds_what_it_last_recorded(tmp_path):
    g = gate(tmp_path, {"list": "list_products", "id": "id"})
    g.shop.products["P-3"] = {"stage": "live", "stock": 5, "store": "S-1"}
    assert g.call("set_stock", product="P-1", stock=20)[0] == "ok" and g.shop.lists == 0
    sync(g.ex, g.b, g.up)
    assert g.call("set_stock", product="P-1", stock=19)[0] == "error"


def test_nothing_is_sent_when_the_list_cannot_be_read_whole(tmp_path):
    g = gate(tmp_path)

    def says(*parts):
        status, said = g.call("set_stock", product="P-1", stock=1)
        assert status == "error" and all(p in said for p in parts), said
        assert g.shop.acts == []
    g.shop.products["P-3"] = {"stage": "live", "stock": 5}                              # in which store?
    says("does not say which Store", "`store`")
    g.shop.products["P-3"]["store"] = {"id": "S-1"}
    says("does not say which Store")
    g.shop.products["P-3"] = {"stage": "live", "stock": "many", "store": "S-1"}
    says("a Product from list_products cannot be checked", "--sync")
    g.shop.products["P-3"]["stock"] = 5

    def fail():
        raise RuntimeError("down")
    g.shop.meanwhile = [fail]
    says("adds up every Product", "nothing was sent", "could not be read whole")
    g.shop.products["P-3"]["store"] = None                                             # it says: in none
    assert g.call("set_stock", product="P-1", stock=20)[0] == "ok"


def test_a_refusal_does_not_say_what_the_caller_may_not_see(tmp_path):
    g = gate(tmp_path)
    g.server = build_proxy(g.ex, g.b, g.up, lambda: "t-dana", audit=tmp_path / "audit")
    for bad in ({"stage": "live", "stock": "987 unannounced", "store": "S-1"}, {"stage": "live", "stock": 1, "store": "Secret Street"}):
        g.shop.products["P-SECRET"] = bad
        status, said = g.call("set_stock", product="P-1", stock=1)
        assert status == "error" and not [w for w in ("SECRET", "987", "Secret") if w in said], said
    log = (tmp_path / "audit").read_text()
    assert "P-SECRET" in log and "987 unannounced" in log and "Secret Street" in log


def move(to, start):
    """`retire` moves a product to the store `to`; P-3 starts in `start`."""
    def edit(raw):
        rules(raw)
        raw["actions"]["retire"]["effects"].insert(0, {"set": {"target.store": f"'{to}'"}})
        raw["transitions"]["Product"]["matrix"]["live"] |= {"retire": "live", "retired": "live"}
        raw["world"]["fixtures"].append({"Product": {"id": "P-3", "stage": "live", "stock": 10, "store": start}})
    return edit


@pytest.mark.parametrize("how", ["before_sums", "sync first", "neither"])
@pytest.mark.parametrize("to, start", [("S-1", "S-2"), ("S-2", "S-1")])
def test_a_row_does_not_undo_a_call_that_is_not_settled(tmp_path, to, start, how):
    """P-3 is being moved, and nobody knows whether it was: it may count, whatever the list says."""
    g = gate(tmp_path, SPEC if how != "neither" else {"list": "list_products", "id": "id"}, edit=move(to, start), products={
        i: {"stage": "live", "stock": 10, "store": s} for i, s in (("P-1", "S-1"), ("P-2", "S-1"), ("P-3", start))})
    g.lose("retire", acts=False, reads=True)
    assert g.call("retire", product="P-3")[0] == "error"
    g.back()
    if how == "sync first":
        r = sync(g.ex, g.b, g.up)
        assert r["held"] == ["P-3"] and r["refreshed"] == []
    status, said = g.call("set_stock", product="P-1", stock=15)                      # 15 + 10, and 10 more if P-3 is there
    assert status == "error", said
    assert g.shop.acts == [] and g.ex.state("P-3")["store"] == to


def test_a_batch_reads_again_what_was_not_settled_at_its_first_read(tmp_path):
    g = gate(tmp_path)
    g.lose("set_stock", acts=False, reads=True)
    assert g.call("set_stock", product="P-2", stock=20)[0] == "error"
    g.back()
    g.shop.meanwhile = [lambda: g.shop.products["P-2"].update(stock=20)]              # the server gets to it after the list
    status, got = g.call("set_stock_batch", calls=[{"product": "P-1", "stock": 11}, {"product": "P-1", "stock": 20}])
    assert status == "ok" and got["done"] == [] and g.shop.acts == []


def test_a_batch_counts_what_appears_in_the_console_during_it(tmp_path):
    g = gate(tmp_path)
    real = g.shop.m._tool_manager._tools["set_stock"].fn

    def then_someone_makes_one(product: str, stock: int):
        out = real(product, stock)
        g.shop.products["P-3"] = {"stage": "live", "stock": 8, "store": "S-1"}
        return out
    g.shop.m._tool_manager._tools["set_stock"].fn = then_someone_makes_one
    status, got = g.call("set_stock_batch", calls=[{"product": "P-1", "stock": 11}, {"product": "P-2", "stock": 12}])
    assert status == "ok" and [e["product"] for e in got["done"]] == ["P-1"], got     # 11 + 12 fits in 30, and 8 more does not
    assert got["refused"][0]["product"] == ["P-2"]


def test_a_batch_reads_the_list_before_each_call_and_counts_what_it_did(tmp_path):
    g = gate(tmp_path)
    g.shop.products["P-3"] = {"stage": "live", "stock": 5, "store": "S-1"}
    status, got = g.call("set_stock_batch", calls=[{"product": p, "stock": n} for p, n in
                                                   (("P-1", 12), ("P-2", 13), ("P-3", 6), ("P-2", 14))])
    assert status == "ok", got
    assert [e["product"] for e in got["done"]] == ["P-1", "P-2"] and got["refused"][0]["product"] == ["P-3", "P-2"]
    assert g.shop.lists == 4


def test_a_call_that_failed_in_a_batch_is_not_in_the_total(tmp_path):
    g = gate(tmp_path)
    real = g.shop.m._tool_manager._tools["set_stock"].fn

    def refuses(product: str, stock: int):
        if product == "P-2":
            raise ToolError("no")
        return real(product, stock)
    g.shop.m._tool_manager._tools["set_stock"].fn = refuses
    status, got = g.call("set_stock_batch", calls=[{"product": "P-2", "stock": 1}, {"product": "P-1", "stock": 29}])
    assert status == "ok" and got["done"] == [] and g.shop.lists == 2                 # P-2 still has 10 on the server


def test_a_store_that_is_new_is_read_before_the_products_that_name_it(tmp_path):
    g = gate(tmp_path)
    g.shop.products["P-3"] = {"stage": "live", "stock": 5, "store": "A-9"}
    assert g.call("set_stock", product="P-1", stock=20, idempotency_key="1")[0] == "error"

    @g.shop.m.tool(annotations={"readOnlyHint": True})
    def list_stores() -> dict:
        return {"items": [{"id": s, "name": s} for s in ("S-1", "S-2", "A-9")]}
    g.b.sync["Store"] = {"list": "list_stores", "id": "id", "before_sums": True}
    status, said = g.call("set_stock", product="P-1", stock=20, idempotency_key="2")
    assert status == "ok", said


def test_a_link_to_many_cannot_be_followed_before_a_sum(tmp_path):
    def shelves(raw):
        rules(raw, "sum(referrers('shelves', target.store), p, p.stock)")
        raw["links"]["shelves"] = {"from": "Product", "to": "Store", "cardinality": "many-to-many"}
    g = gate(tmp_path, {"list": "list_products", "id": "id"}, shelves)
    assert check(g.d, g.b, confirmation=False) == []
    g.b.sync["Product"] = dict(SPEC)
    [said] = check(g.d, g.b, confirmation=False)
    assert "link shelves, which names many" in said


def test_only_a_call_whose_rules_add_them_up_reads_the_list(tmp_path):
    g = gate(tmp_path)
    assert g.call("retire", product="P-2")[0] == "ok" and g.shop.lists == 0


def test_what_changed_here_while_the_list_was_read_is_read_again(tmp_path):
    g = gate(tmp_path)

    def moved(stock):
        def go():
            g.shop.products["P-2"]["stock"] = stock
            record_from_server(g.ex, "Product", "P-2", {"stage": "live", "stock": stock, "store": "S-1"}, "x")
        return go
    g.shop.meanwhile = [moved(15)]                                                    # after the first answer was made
    assert g.call("set_stock", product="P-1", stock=20)[0] == "error" and g.shop.lists == 2
    assert g.ex.state("P-2")["stock"] == 15
    g.shop.meanwhile = [moved(n) for n in (1, 2, 3)]
    status, said = g.call("set_stock", product="P-1", stock=1)
    assert status == "error" and "kept changing" in said and g.shop.acts == []


def test_a_sum_by_stage_does_not_trust_a_stage_the_server_denies(tmp_path):
    def live(raw):
        rules(raw, "sum(referrers('store', target.store), p, p.stock, p.id != target.id and p.stage == 'retired')")
    g = gate(tmp_path, edit=live)
    g.shop.products["P-2"] = {"stage": "retired", "stock": 25, "store": "S-1"}
    status, said = g.call("set_stock", product="P-1", stock=10)
    assert status == "error" and "another stage on the server" in said and "P-2" not in said and g.shop.acts == []
    odd = gate(tmp_path, edit=lambda raw: rules(raw, "sum(referrers('store', target.store), p, p.stock, p.id != target.id and "
                                                "p.stage == 'retired' and any(['a'], t, t != p.id))"))       # what it reads cannot be told
    odd.shop.products["P-2"] = {"stage": "retired", "stock": 25, "store": "S-1"}
    assert odd.call("set_stock", product="P-1", stock=10)[0] == "error" and odd.shop.acts == []
    plain = gate(tmp_path)                                                            # one that reads no stage goes on
    plain.shop.products["P-2"]["stage"] = "retired"
    assert plain.call("set_stock", product="P-1", stock=10)[0] == "ok"


def test_check_says_what_a_total_misses(tmp_path):
    def told(spec, edit=rules):
        return cautions(gate(tmp_path, spec, edit).d, gate(tmp_path, spec, edit).b)
    assert told(SPEC) == []
    [one] = told({"list": "list_products", "id": "id"})
    assert "actions.set_stock.room" in one and "`before_sums: true`" in one
    [kept] = told(SPEC, lambda raw: rules(raw, "sum(target.store.products, p, p.stock)"))
    assert "target.store.products" in kept and "`referrers('store', target.store)`" in kept


def test_check_looks_at_every_action_that_adds_up(tmp_path):
    def told(edit):
        g = gate(tmp_path, {"list": "list_products", "id": "id"}, edit)
        return cautions(g.d, g.b)

    def timer(raw):
        rules(raw)
        raw["actions"]["set_stock"].pop("preconditions")
        raw["actions"]["restock"]["preconditions"] = [{"id": "room", "reason": ROOM, "check": f"{ALL} + 15 <= 30"}]

    def local(raw):
        timer(raw)
        raw["actions"]["restock"]["effects"] = []
        raw["actions"]["restock"]["actor"] = ["support"]

    def sent(raw):
        rules(raw)
        raw["actions"]["set_stock"].pop("preconditions")
        raw["actions"]["set_stock"]["effects"][0] = {"set": {"target.stock": f"30 - {ALL}"}}

    def other(raw):
        rules(raw, "sum(referrers('store', target.store), p, p.stock * p.store.weight)")
        raw["objects"]["Store"]["properties"]["weight"] = {"type": "integer", "optional": True}
    assert "actions.restock.room" in told(timer)[0]
    assert "calls no tool of the server" in told(local)[0]
    assert "actions.set_stock.effects[0].target.stock" in told(sent)[0]
    assert ["Product" in told(other)[0], "Store" in told(other)[1]] == [True, True]


def test_a_required_link_that_is_null_is_not_an_answer(tmp_path):
    def required(raw):
        rules(raw)
        raw["links"]["store"]["required"] = True
    g = gate(tmp_path, edit=required)
    g.shop.products["P-2"]["store"] = None
    status, said = g.call("set_stock", product="P-1", stock=30)
    assert status == "error" and "does not say which Store" in said and g.shop.acts == []


def test_what_load_read_is_not_undone_by_the_list(tmp_path):
    g = gate(tmp_path)
    real = g.shop.m._tool_manager._tools["list_products"].fn

    def late():
        out = real()
        out["items"][0]["stock"] = 3                                                  # the list lags behind the object's own page
        return out
    g.shop.m._tool_manager._tools["list_products"].fn = late
    g.shop.products["P-1"]["stock"] = 12
    g.call("set_stock", product="P-1", stock=99)
    assert g.ex.state("P-1")["stock"] == 12


def test_two_calls_at_once_keep_the_total(tmp_path):
    """Each fine alone, room for one."""
    from test_proxy_parallel import Rig
    r = Rig(tmp_path, lambda raw: (rules(raw), raw["world"]["fixtures"].append(
        {"Product": {"id": "P-3", "stage": "live", "stock": 5, "store": "S-1"}})))
    for p, n in (("P-1", 10), ("P-2", 10), ("P-3", 5)):
        r.shop.products[p] = {"stage": "live", "stock": n, "store": "S-1"}
    r.g.b.sync["Product"] = dict(SPEC)
    r.slow("P-1")
    first = threading.Thread(target=lambda: r.set("P-1", 14))
    first.start()
    assert r.inside["P-1"].wait(10)
    second = r.set("P-2", 14)
    r.go("P-1")
    first.join(10)
    third = r.set("P-2", 14)
    assert "14" not in json.dumps([a for a in r.shop.acts if a[1] == "P-2"]), (second, third)
    assert sum(p["stock"] for p in r.shop.products.values()) == 29


@pytest.mark.parametrize("extra", ["target.store.id == 'S-1'", "target.store.id in ['S-1', 'S-2']", "true"])
def test_the_harness_keeps_the_worlds_ids(extra):
    def edit(raw):
        rules(raw)
        raw["actions"]["set_stock"]["preconditions"].append({"id": "main", "reason": "Only the main store.", "check": extra})
        raw["reservations"] = {"one": {"on": "Product", "key": "target.id", "while_in": ["live"]}}
    r = run_harness(domain(edit), levels=("model", "execution", "mcp"))
    assert r.ok, r.findings[:3]


def test_the_harness_plans_on_the_object_it_tries():
    """The only example is a draft; the case tries it live, and so must the plan count it."""
    def edit(raw):
        rules(raw)
        raw["objects"]["Product"]["properties"]["stage"]["enum"].append("draft")
        m = raw["transitions"]["Product"]["matrix"]
        m["draft"] = {**{a: "n/a" for a in m["live"]}, "open": "live"}
        for stage in ("live", "retiring", "retired"):
            m[stage]["open"] = "n/a"
        raw["actions"]["open"] = {"description": "Open it.", "actor": ["support"], "target": "Product"}
        raw["actions"]["set_stock"]["preconditions"][0]["check"] = \
            "sum(referrers('store', target.store), p, p.stock, p.stage == 'live') + params.stock <= 12"
        raw["world"]["fixtures"] = [{"Store": {"id": "S-1", "name": "s", "products": ["P-1"]}},
                                    {"Product": {"id": "P-1", "stage": "draft", "stock": 10, "store": "S-1"}}]
    r = run_harness(domain(edit), levels=("model", "execution"))
    assert r.ok, r.findings[:3]


def test_the_harness_gives_each_case_its_own_objects():
    r = run_harness(domain(rules), levels=("model", "execution"))
    assert r.ok, r.findings[:3]

    def less(raw):
        rules(raw)
        raw["actions"]["set_stock"]["preconditions"][0]["check"] = f"{ALL} + params.stock < 30"
    from toprope.harness.run import Harness
    r = Harness(domain(rules), levels=("model", "execution"), implementation=domain(less)).run(explore_examples=0, races=False)
    assert any(f.case.startswith("limit:set_stock.room@") and f.case.endswith("stock=20") for f in r.findings if f.kind == "expectation")
