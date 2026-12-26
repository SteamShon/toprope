"""A limit over several objects counts a call whose outcome is not known (ADR-0074 §2)."""
import pytest

from test_proxy_calls import Gate, Shop, _no_leftover_tools, domain, tools  # noqa: F401  (a fixture)

LIMIT = "Another one is already empty."


def fixtures(raw, **more):
    raw["world"]["fixtures"] = [{"Product": {"id": i, "stage": "live", "stock": 10, **{k: v.get(i) for k, v in more.items() if i in v}}}
                                for i in ("P-1", "P-2", "P-3")]


def empties(raw):
    """Setting the stock empties a product. Only the reply records it, as a screen's must."""
    raw["actions"]["stocked"]["effects"] = [{"set": {"target.stock": "0"}}]
    raw["actions"]["stocked"]["preconditions"] = [{"id": "worked", "check": "params.ok", "reason": "It did not work."}]


def by_link(raw):
    empties(raw)
    raw["links"] = {"peer": {"from": "Product", "to": "Product", "cardinality": "many-to-one"}}
    raw["actions"]["set_stock"]["preconditions"] = [
        {"id": "one-empty", "check": "target.peer == null or target.peer.stock != 0", "reason": LIMIT}]
    fixtures(raw, peer={"P-2": "P-1"})


def by_referrers(raw):
    empties(raw)
    raw["links"] = {"peer": {"from": "Product", "to": "Product", "cardinality": "many-to-one"}}
    raw["actions"]["set_stock"]["preconditions"] = [
        {"id": "one-empty", "check": "count(referrers('peer'), x, x.stock == 0) == 0", "reason": LIMIT}]
    fixtures(raw, peer={"P-1": "P-2"})


def gate(tmp_path, edit, load=False):
    shop = Shop()
    shop.products |= {i: {"stage": "live", "stock": 10} for i in ("P-2", "P-3")}
    t = tools()
    if not load:
        del t["set_stock"]["load"]             # the shop's own numbers are not the point here
    g = Gate(tmp_path, shop, domain(edit), t)
    assert not g.problems, g.problems
    return g


def send(g, product, key=None):
    n = len(g.shop.acts)
    o = g.ex.submit("t-dana", "set_stock", product, {"stock": 0}, key or f"{product}/{n}")
    return o, len(g.shop.acts) - n


@pytest.mark.parametrize("rule", [by_link, by_referrers])
def test_a_limit_over_objects_counts_a_call_that_may_have_happened(tmp_path, rule):
    from toprope.proxy import resolve_unknown
    g = gate(tmp_path, rule)
    g.lose("set_stock")
    send(g, "P-1")
    g.up.call = g.real
    o, sent = send(g, "P-2", "k")
    assert (o.code, o.held, sent) == ("unknown", True, 0)
    assert "P-1" not in o.reason                                    # the caller may not be allowed to see the link
    assert len(resolve_unknown(g.ex, g.b, g.up)["happened"]) == 1
    o, sent = send(g, "P-2", "k")                                   # the same key: it was not used up
    assert (o.code, sent) == ("one-empty", 0)


@pytest.mark.parametrize("rule", [by_link, by_referrers])
def test_an_object_no_rule_reads_is_not_held(tmp_path, rule):
    g = gate(tmp_path, rule)
    g.lose("set_stock")
    send(g, "P-1")
    g.up.call = g.real
    o, sent = send(g, "P-3")
    assert o.ok and sent == 1


def test_a_call_that_did_not_happen_lets_the_other_go(tmp_path):
    from toprope.proxy import resolve_unknown
    g = gate(tmp_path, by_link)
    g.lose("set_stock", acts=False)
    send(g, "P-1")
    g.up.call = g.real
    assert send(g, "P-2")[0].held
    assert len(resolve_unknown(g.ex, g.b, g.up)["did_not_happen"]) == 1
    o, sent = send(g, "P-2")
    assert o.ok and sent == 1


def test_a_refusal_by_the_rules_is_said_as_such(tmp_path):
    def both(raw):
        by_link(raw)
        raw["actions"]["set_stock"]["preconditions"].append({"id": "small", "check": "params.stock < 100", "reason": "Too many."})
    g = gate(tmp_path, both)
    g.lose("set_stock")
    send(g, "P-1")
    assert g.ex.submit("t-dana", "set_stock", "P-2", {"stock": 500}, "k").code == "small"


def test_a_call_whose_reply_will_link_its_object_is_counted(tmp_path):
    """No object refers to P-2 yet, but the open call's reply will make P-1 do so."""
    def later(raw):
        by_referrers(raw)
        fixtures(raw)
        raw["actions"]["retired"]["effects"] = [{"set": {"target.peer": "'P-2'"}}]
        raw["transitions"]["Product"]["matrix"]["live"]["retired"] = "live"
        raw["transitions"]["Product"]["matrix"]["live"]["retire"] = "live"
    g = gate(tmp_path, later)
    g.lose("retire")
    g.ex.submit("t-dana", "retire", "P-1", {}, "r")
    g.up.call = g.real
    o, sent = send(g, "P-2")
    assert (o.code, sent) == ("unknown", 0)


def test_a_call_whose_reply_creates_the_object_is_counted(tmp_path):
    """The gate has no P-9 yet to count: only the open call says that there may be one."""
    from toprope.handoff import unsettled_elsewhere
    from toprope.types import Event
    d = domain(by_referrers)
    d.actions["made"].creates, d.actions["made"].target = "Product", None
    g = gate(tmp_path, by_referrers)
    s = g.ex.store
    s.append("effect:mcp:create_product:O-1@1", 0, [Event("EffectSent", "effect:mcp:create_product:O-1@1", "Order", at=g.ex.clock(), actor={"id": "system"}, payload={
        "object": "O-1", "service": "mcp:create_product", "reply": "made"})])
    assert unsettled_elsewhere(d, s, {("link", "peer")}, "P-2") == [("mcp:create_product:O-1@1", "O-1")]
    d.links["of"] = d.links["peer"].model_copy(update={"from_": "Order"})
    assert unsettled_elsewhere(d, s, {("link", "of")}, "P-2") == []        # it creates no order
    assert unsettled_elsewhere(d, s, {("object", "P-1")}, "P-2") == []


def chained(raw):
    """Emptying a product sets its peer going too, whose own rule reads the first."""
    by_link(raw)
    raw["actions"]["restock"]["preconditions"] = [
        {"id": "peer-empty", "check": "target.peer != null and target.peer.stock == 0", "reason": "Its peer is not empty."}]
    raw["reactions"] = {"follow": {"on": "Product", "when": "target.stock == 0", "do": "restock", "to": "referrers('peer')"}}


def test_what_a_reply_sets_off_may_read_the_object_it_settles(tmp_path):
    g = gate(tmp_path, chained)
    assert send(g, "P-1")[0].ok
    assert [a[1] for a in g.shop.acts] == ["P-1", "P-2"]


def test_a_reaction_that_reads_an_open_call_is_taken_after_it(tmp_path):
    def two(raw):
        chained(raw)
        raw["links"]["other"] = {"from": "Product", "to": "Product", "cardinality": "many-to-one"}
        raw["actions"]["restock"]["preconditions"].append(
            {"id": "other-full", "check": "target.other.stock != 0", "reason": LIMIT})
        fixtures(raw, peer={"P-2": "P-1"}, other={"P-2": "P-3"})
    from toprope.proxy import resolve_unknown
    g = gate(tmp_path, two)
    g.lose("set_stock", acts=False)
    send(g, "P-3")
    g.up.call = g.real
    assert send(g, "P-1")[0].ok and [a[1] for a in g.shop.acts] == ["P-1"]
    resolve_unknown(g.ex, g.b, g.up)
    assert [a[1] for a in g.shop.acts] == ["P-1", "P-2"]


@pytest.mark.parametrize("happened", [True, False])
def test_a_screen_is_read_again_before_the_other_is_held(tmp_path, happened):
    from toprope.proxy import guard
    g = gate(tmp_path, by_link, load=True)
    looked, given = [], []
    g.lose("set_stock", acts=happened)
    send(g, "P-1")
    g.up.call = g.real
    guard(g.ex, g.b, g.up)

    def look(oid):
        from toprope.proxy import resolve_unknown
        looked.append(oid)
        g.ex.readings = {}
        return resolve_unknown(g.ex, g.b, g.up, oid=oid, again=True)
    g.ex.look_again, real = look, g.ex.before_send
    g.ex.before_send = lambda p, read: (given.append(set(read)), real(p, read))[1]
    o, sent = send(g, "P-2")
    assert looked == ["P-1"] and (o.code, sent) == (("one-empty", 0) if happened else (None, 1))
    assert given == ([] if happened else [{("P-2", "get_product")}])     # its own reading, not lost by looking


def test_a_call_that_waits_is_counted_too(tmp_path):
    """The action's second call will still be sent: the limit may not count on it staying out."""
    def two_calls(raw):
        by_link(raw)
        raw["actions"]["retire"]["effects"] = [
            *raw["actions"]["retire"]["effects"], *raw["actions"]["set_stock"]["effects"]]
        raw["actions"]["retire"]["effects"][1]["with"]["stock"] = "0"
        for a in ("retire", "retired"):
            raw["transitions"]["Product"]["matrix"]["live"][a] = "live"
    from toprope.handoff import Outbox, open_effects, waiting_effects
    g = gate(tmp_path, two_calls)
    g.lose("retire", acts=False)
    g.ex.submit("t-dana", "retire", "P-1", {}, "r")
    assert waiting_effects(g.ex.store, "P-1")
    box = Outbox(g.ex)
    eid = open_effects(g.ex.store, "P-1")[0]
    box.settle(box.entry(g.ex.store.read(f"effect:{eid}")[-1]), {"ok": True, "error": ""}, reopen=True)
    g.up.call = g.real
    assert not open_effects(g.ex.store, "P-1") and waiting_effects(g.ex.store, "P-1")
    o, sent = send(g, "P-2")
    assert (o.code, sent) == ("unknown", 0)
