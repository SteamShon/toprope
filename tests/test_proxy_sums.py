"""A total holds what was changed on the server too: links are read from it, a rule asks for every object that
points at another, and the list is read whole before a call whose rules add it up (ADR-0077 §3)."""
import json
import threading

import pytest
import yaml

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


def test_the_links_the_server_names_are_recorded_and_anything_else_there_is_left(tmp_path):
    ex = gate(tmp_path).ex

    def store_of(v):
        record_from_server(ex, "Product", "P-9", {"stage": "live", "stock": 1, **({} if v == "-" else {"store": v})}, "x")
        return ex.state("P-9").get("store")
    assert [store_of(v) for v in ("S-1", "-", {"id": "S-2"}, "", True, "S-2", 7, None)] == ["S-1"] * 5 + ["S-2", "7", None]
    for v, kept in ((["P-9", 3], ["P-9", "3"]), (4, ["P-9", "3"]), ([{"id": "P-1"}], ["P-9", "3"]), ([], [])):
        record_from_server(ex, "Store", "S-1", {"products": v}, "x")
        assert ex.state("S-1")["products"] == kept
    record_from_server(ex, "Store", "S-1", {"store": "S-2"}, "x")                    # a link of another type's
    assert "store" not in ex.state("S-1")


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
    says("P-3", "cannot be checked")
    g.shop.products["P-3"]["stock"] = 5

    def fail():
        raise RuntimeError("down")
    g.shop.meanwhile = [fail]
    says("adds up every Product", "nothing was sent")
    g.shop.products["P-3"]["store"] = None                                             # it says: in none
    assert g.call("set_stock", product="P-1", stock=20)[0] == "ok"


def test_a_batch_reads_the_list_once_and_counts_what_it_did(tmp_path):
    g = gate(tmp_path)
    g.shop.products["P-3"] = {"stage": "live", "stock": 5, "store": "S-1"}
    status, got = g.call("set_stock_batch", calls=[{"product": p, "stock": n} for p, n in
                                                   (("P-1", 12), ("P-2", 13), ("P-3", 6), ("P-2", 14))])
    assert status == "ok", got
    assert [e["product"] for e in got["done"]] == ["P-1", "P-2"] and got["refused"][0]["product"] == ["P-3", "P-2"]
    assert g.shop.lists == 1
    g.call("set_stock_batch", calls=[{"product": "P-1", "stock": 1}])
    assert g.shop.lists == 2                                                          # each request reads it again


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


def test_the_harness_gives_each_case_its_own_objects():
    r = run_harness(domain(rules), levels=("model", "execution"))
    assert r.ok, r.findings[:3]

    def less(raw):
        rules(raw)
        raw["actions"]["set_stock"]["preconditions"][0]["check"] = f"{ALL} + params.stock < 30"
    from toprope.harness.run import Harness
    r = Harness(domain(rules), levels=("model", "execution"), implementation=domain(less)).run(explore_examples=0, races=False)
    assert any(f.case.startswith("limit:set_stock.room@") and f.case.endswith("stock=20") for f in r.findings if f.kind == "expectation")
