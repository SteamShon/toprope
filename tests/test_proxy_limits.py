"""A limit over several objects counts a call whose outcome is not known (ADR-0074 §2)."""
from datetime import UTC, datetime

import pytest

from toprope import kernel
from toprope.handoff import Outbox, open_effects, waiting_effects
from toprope.proxy import guard, resolve_unknown, resolve_unknown_by_person
from toprope.store import open_store
from toprope.types import Event

from test_proxy_calls import IDS, Gate, Shop, _no_leftover_tools, domain, tools  # noqa: F401  (a fixture)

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


@pytest.mark.parametrize("name", ["target.peer", "peer"])
def test_a_call_whose_reply_will_link_its_object_is_counted(tmp_path, name):
    """No object refers to P-2 yet, but the open call's reply will make P-1 do so."""
    def later(raw):
        by_referrers(raw)
        fixtures(raw)
        raw["actions"]["retired"]["effects"] = [{"set": {name: "'P-2'"}}]
        raw["transitions"]["Product"]["matrix"]["live"]["retired"] = "live"
        raw["transitions"]["Product"]["matrix"]["live"]["retire"] = "live"
    g = gate(tmp_path, later)
    g.lose("retire")
    g.ex.submit("t-dana", "retire", "P-1", {}, "r")               # and the server cannot be read yet
    o, sent = send(g, "P-2")
    assert (o.code, sent) == ("unknown", 0)


def test_a_call_whose_reply_creates_the_object_is_counted():
    """The gate has no product yet to count: only the open call says that there may be one."""
    from toprope.handoff import unsettled_elsewhere
    d = domain(by_referrers)
    d.actions["made"].creates, d.actions["made"].target = "Product", None
    d.objects["Order"] = d.objects["Product"]
    d.actions["create"].creates = "Order"
    s = open_store("memory")

    def ev(stream, etype, **payload):
        return Event(etype, stream, "Order", at=datetime.now(UTC), actor={"id": "system"}, payload=payload)
    s.append("O-1", 0, [ev("O-1", "EffectRequested", service="mcp:create_product", reply="made", inputs={})])
    s.append("O-2", 0, [ev("O-2", "EffectRequested", service="mcp:retire", reply="retired", inputs={})])     # links nothing
    eid = "mcp:create_product:O-1@1"
    assert unsettled_elsewhere(d, s, {("link", "peer")}, "P-2") == [(eid, "O-1")]
    assert unsettled_elsewhere(d, s, {("link", "peer")}, "P-2", unsent=False) == []
    s.append(f"effect:{eid}", 0, [ev(f"effect:{eid}", "EffectSent", object="O-1", service="mcp:create_product", reply="made")])
    assert unsettled_elsewhere(d, s, {("link", "peer")}, "P-2", unsent=False) == [(eid, "O-1")]
    assert unsettled_elsewhere(d, s, {("object", "P-1")}, "P-2") == []
    d.links["of"] = d.links["peer"].model_copy(update={"from_": "Order"})
    assert unsettled_elsewhere(d, s, {("link", "of")}, "P-2") == []        # it creates no order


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
    g = gate(tmp_path, two)
    g.lose("set_stock", acts=False)
    send(g, "P-3")
    g.up.call = g.real
    assert send(g, "P-1")[0].ok and [a[1] for a in g.shop.acts] == ["P-1"]
    resolve_unknown(g.ex, g.b, g.up)
    assert [a[1] for a in g.shop.acts] == ["P-1", "P-2"]


@pytest.mark.parametrize("happened", [True, False])
def test_a_screen_is_read_again_before_the_other_is_held(tmp_path, happened):
    g = gate(tmp_path, by_link, load=True)
    g.b.tools["set_stock"].read_back["settle_after"] = "0s"          # else "not yet" would settle nothing here
    looked, given = [], []
    g.lose("set_stock", acts=happened)
    send(g, "P-1")
    g.up.call = g.real
    guard(g.ex, g.b, g.up)

    def look(oid):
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


def both_empty(raw, when, **links):
    """A reaction empties products; each may be only while its peer is not."""
    empties(raw)
    raw["links"] = {n: {"from": "Product", "to": "Product", "cardinality": "many-to-one"} for n in links}
    raw["actions"]["restock"]["effects"][0]["with"]["stock"] = "0"
    raw["actions"]["restock"]["preconditions"] = [
        {"id": "one-empty", "check": "target.peer == null or target.peer.stock != 0", "reason": LIMIT}]
    raw["reactions"] = {"follow": {"on": "Product", "when": when, "do": "restock", "to": "referrers('of')"}}
    fixtures(raw, **links)


def test_calls_one_reaction_sets_off_count_each_other(tmp_path):
    g = gate(tmp_path, lambda raw: both_empty(raw, "target.stock == 0", of={"P-2": "P-1", "P-3": "P-1"},
                                              peer={"P-2": "P-3", "P-3": "P-2"}))
    send(g, "P-1")
    assert [a[1] for a in g.shop.acts] == ["P-1", "P-2"]


def test_a_reaction_counts_the_call_of_the_action_that_set_it_off(tmp_path):
    """The reaction runs before that call is sent. It is not lost: it is decided once the call is settled."""
    def edit(raw):
        both_empty(raw, "target.asked", of={"P-2": "P-1"}, peer={"P-2": "P-1"})
        raw["objects"]["Product"]["properties"]["asked"] = {"type": "boolean", "optional": True}
        raw["actions"]["set_stock"]["effects"].insert(0, {"set": {"target.asked": True}})
    g = gate(tmp_path, edit)
    send(g, "P-1")
    assert [a[1] for a in g.shop.acts] == ["P-1"]
    assert g.ex.store.claimed(("system", "restock", "P-2", "reaction:follow:P-1@2:P-2"))


def test_reactions_that_wait_for_a_call_still_stop_at_the_depth_limit(tmp_path):
    def edit(raw):
        both_empty(raw, "target.n > old.n", of={"P-2": "P-1", "P-1": "P-2"}, peer={"P-2": "P-1", "P-1": "P-2"})
        raw["actions"]["restock"]["preconditions"][0]["check"] = "target.peer.stock >= 0"
        raw["objects"]["Product"]["properties"]["n"] = {"type": "integer"}
        for a in ("restock", "set_stock"):
            raw["actions"][a]["effects"].insert(0, {"set": {"target.n": "target.n + 1"}})
        for f in raw["world"]["fixtures"]:
            f["Product"]["n"] = 0
    g = gate(tmp_path, edit)
    g.lose("none")
    acts = g.up.call

    def call(name, args):
        assert len(g.shop.acts) < 50, "it does not stop"
        return acts(name, args)
    g.up.call = call
    send(g, "P-1")
    assert 1 < len(g.shop.acts) <= g.ex.REACTION_DEPTH + 1


def marked(g):
    """An earlier call: from it on, the store shows which calls were sent."""
    assert send(g, "P-3")[1] == 1
    g.shop.acts.clear()


def killed(g, product, stock, key):
    """The proxy stops after the action is recorded, and before its call is marked as sent."""
    def stop(p, read):
        raise KeyboardInterrupt
    real, g.ex.before_send = g.ex.before_send, stop
    with pytest.raises(KeyboardInterrupt):
        g.ex.submit("t-dana", "set_stock", product, {"stock": stock}, key)
    g.ex.before_send = real


def test_a_call_that_was_allowed_and_never_sent_is_counted_until_it_is_settled(tmp_path):
    g = gate(tmp_path, by_link)
    marked(g)
    killed(g, "P-1", 5, "a")
    for product in ("P-2", "P-1"):                       # the object itself too
        o, sent = send(g, product)
        assert (o.code, o.held, sent) == ("unknown", True, 0)
    g.shop.products["P-1"]["stock"] = 40                 # the shop moved on: the old call must not undo that
    gone, = resolve_unknown(g.ex, g.b, g.up)["did_not_happen"]
    assert (gone["object"], gone["code"]) == ("P-1", "never-sent") and "stopped before it sent" in gone["reason"]
    assert not any(resolve_unknown(g.ex, g.b, g.up).values()) and not g.shop.acts
    assert send(g, "P-2")[1] == 1


def test_the_same_key_still_sends_a_call_that_was_never_sent(tmp_path):
    g = gate(tmp_path, by_link)
    killed(g, "P-1", 5, "a")
    o = g.ex.submit("t-dana", "set_stock", "P-1", {"stock": 5}, "a")
    g.ex._dispatch_events(list(o.events))                # as the proxy's tool does
    assert g.shop.acts == [("set", "P-1", 5)] and not any(resolve_unknown(g.ex, g.b, g.up).values())


def test_a_reaction_does_not_go_past_a_call_that_was_never_sent(tmp_path):
    g = gate(tmp_path, chained)
    marked(g)
    killed(g, "P-2", 5, "a")
    send(g, "P-1")
    assert [a[1] for a in g.shop.acts] == ["P-1"]
    assert resolve_unknown(g.ex, g.b, g.up)["reactions"][0]["status"] == "ok"
    assert [a[1:] for a in g.shop.acts] == [("P-1", 0), ("P-2", 15)]


def test_a_reaction_to_a_stage_the_reply_ends_is_not_lost(tmp_path):
    def edit(raw):
        by_link(raw)
        raw["actions"]["restock"]["preconditions"] = [{"id": "peer", "check": "target.peer.stage != 'live'", "reason": "It is live."}]
        raw["reactions"] = {"follow": {"on": "Product", "when": "target.stage == 'retiring'", "do": "restock", "to": "referrers('peer')"}}
    g = gate(tmp_path, edit)
    g.ex.submit("t-dana", "retire", "P-1", {}, "r")
    assert g.ex.state("P-1")["stage"] == "retired" and [a[:2] for a in g.shop.acts] == [("retire", "P-1"), ("set", "P-2")]


def test_what_looking_again_sets_off_starts_at_no_depth(tmp_path):
    g = gate(tmp_path, by_link)
    g.lose("set_stock")
    send(g, "P-1")
    depths = []
    g.ex.look_again = lambda oid: depths.append(g.ex._reaction_depth)
    g.ex._reaction_depth = 3
    try:
        g.ex.submit("t-dana", "set_stock", "P-2", {"stock": 0}, "k")
        assert (depths, g.ex._reaction_depth) == ([0], 3)
    finally:
        g.ex._reaction_depth = 0


def test_a_reaction_whose_page_could_not_be_read_is_not_tried_twice_at_once(tmp_path):
    def edit(raw):
        chained(raw)
        raw["actions"]["stocked"]["preconditions"] = []
    g = gate(tmp_path, edit, load=True)
    del g.shop.products["P-2"]
    send(g, "P-1")
    assert g.shop.reads.count("P-2") == 1


def test_a_never_sent_call_that_a_later_one_went_past_is_dropped(tmp_path):
    """An older proxy let the later call go."""
    g = gate(tmp_path, by_link)
    marked(g)
    killed(g, "P-1", 5, "a")
    services, g.ex.services = g.ex.services, None
    o = g.ex.submit("t-dana", "set_stock", "P-1", {"stock": 7}, "b")
    g.ex.services = services
    g.ex._dispatch_events(list(o.events))
    assert resolve_unknown(g.ex, g.b, g.up)["did_not_happen"][0]["code"] == "never-sent"
    assert g.shop.acts == [("set", "P-1", 7)]


@pytest.mark.parametrize("services", [None, "only the kernel's"])
def test_a_process_that_sends_nothing_is_not_held_by_calls_it_did_not_send(tmp_path, services):
    g = gate(tmp_path, by_link)
    g.ex.services = services
    kernel.UPSTREAM_SERVICES.clear()
    assert [send(g, p)[0].ok for p in ("P-1", "P-1", "P-2")] == [True] * 3


def test_looking_again_leaves_no_old_reading_or_open_call_behind(tmp_path):
    """Settling P-1 sets a call off on P-2, the object being decided, and its answer is lost."""
    g, down = gate(tmp_path, chained, load=True), set()

    def call(tool, args):                                            # each answer is lost, and then its product cannot be read
        if args["product"] in down:
            raise ConnectionError("the server cannot be reached")
        out = g.real(tool, args)
        if tool == "set_stock":
            down.add(args["product"])
            raise TimeoutError("no answer")
        return out
    g.up.call = call
    send(g, "P-1")
    down.clear()
    g.ex.look_again = lambda oid: resolve_unknown(g.ex, g.b, g.up, oid=oid, again=True)
    o, sent = send(g, "P-2")
    assert open_effects(g.ex.store, "P-2") and (o.code, o.held) == ("unknown", True)
    assert not waiting_effects(g.ex.store, "P-2")


def test_what_the_reading_allows_is_checked_too(tmp_path):
    """The gate's old number refuses P-2. The page shows a new one, and then the limit counts."""
    def edit(raw):
        by_link(raw)
        raw["actions"]["set_stock"]["preconditions"].insert(0, {"id": "enough", "check": "target.stock >= 20", "reason": "Too few."})
        raw["world"]["fixtures"][0]["Product"]["stock"] = 20
    g = gate(tmp_path, edit, load=True)
    g.shop.products["P-1"]["stock"] = g.shop.products["P-2"]["stock"] = 20
    g.lose("set_stock")
    send(g, "P-1")
    g.up.call = g.real
    o, sent = send(g, "P-2")
    assert (o.code, sent) == ("unknown", 0)


def test_nothing_is_looked_at_again_while_a_reply_is_applied(tmp_path):
    g = gate(tmp_path, lambda raw: both_empty(raw, "target.stock == 0", of={"P-2": "P-1"}, peer={"P-2": "P-3"}))
    g.lose("set_stock")
    send(g, "P-3")
    g.up.call = g.real
    during = []
    g.ex.look_again = lambda oid: during.append((oid, bool(g.ex._settling or g.ex._dispatching)))
    send(g, "P-1")
    assert during == [("P-3", False)]                       # once the command ended


def test_what_a_reply_sets_off_on_its_own_object_does_not_wait_for_the_next_call(tmp_path):
    """That call is this command's own, and is sent in its turn."""
    def edit(raw):
        both_empty(raw, "target.stock == 0", of={"P-1": "P-1"}, peer={})
        raw["actions"]["set_stock"]["effects"].append({"call": "mcp:retire", "with": {"product": "target.id"}, "reply": "retired"})
        raw["transitions"]["Product"]["matrix"]["live"]["retired"] = "live"
        raw["links"]["peer"] = raw["links"]["of"]
    g = gate(tmp_path, edit)
    send(g, "P-1")
    assert [a[0] for a in g.shop.acts] == ["set", "retire", "set"]
    assert not [a for a in g.ex.store.read_attempts("P-1") if a.type == "ReactionHeld"]


def test_a_command_takes_only_the_reactions_it_held_itself(tmp_path):
    """For those alone `when` is not asked again; an older one still needs its reason."""
    g = gate(tmp_path, chained)
    g.ex._note_held("ReactionHeld", "follow", "P-1", "P-2", "older", code="unknown", at=1)
    g.ex._noted = []
    assert g.ex.retry_held([("follow", "P-1", "mine")]) == []
    assert [r["status"] for r in g.ex.retry_held()] == ["dropped"]


def test_a_call_no_mark_can_speak_for_is_unknown(tmp_path):
    """A version before the marks may have sent it: the server is asked, not assumed untouched."""
    g = gate(tmp_path, by_link)
    killed(g, "P-1", 0, "a")
    g.shop.products["P-1"]["stock"] = 0                  # it did
    marked(g)
    assert resolve_unknown(g.ex, g.b, g.up)["happened"][0]["object"] == "P-1"
    assert send(g, "P-2")[0].code == "one-empty"


def decided(g, product):
    """A person says that the open call on `product` happened. `--resolve-unknown` opens no upstream."""
    services, g.ex.services = g.ex.services, None
    registered = dict(kernel.UPSTREAM_SERVICES)
    kernel.UPSTREAM_SERVICES.clear()
    resolve_unknown_by_person(g.ex, open_effects(g.ex.store, product)[0], True, IDS.resolve("t-dana"))
    kernel.UPSTREAM_SERVICES.update(registered)
    g.ex.services = services
    assert not g.ex.leave_unsent


def test_what_a_person_s_decision_sets_off_is_sent_by_the_next_look(tmp_path):
    g = gate(tmp_path, chained)
    marked(g)
    g.lose("set_stock")
    send(g, "P-1")
    g.up.call = g.real
    decided(g, "P-1")
    assert resolve_unknown(g.ex, g.b, g.up)["sent"][0]["object"] == "P-2"
    assert [a[1:] for a in g.shop.acts] == [("P-1", 0), ("P-2", 15)]


def test_calls_a_person_s_decision_sets_off_count_each_other(tmp_path):
    g = gate(tmp_path, lambda raw: both_empty(raw, "target.stock == 0", of={"P-2": "P-1", "P-3": "P-1"},
                                              peer={"P-2": "P-3", "P-3": "P-2"}))
    g.lose("set_stock")
    send(g, "P-1")
    g.up.call = g.real
    decided(g, "P-1")
    for _ in range(2):
        resolve_unknown(g.ex, g.b, g.up)
    assert [a[1] for a in g.shop.acts] == ["P-1", "P-2"]


def test_calls_over_the_limit_of_one_dispatch_wait_for_the_next_look(tmp_path):
    g = gate(tmp_path, by_link)
    marked(g)
    services, g.ex.services = g.ex.services, None
    events = [e for p in ("P-1", "P-3") for e in g.ex.submit("t-dana", "set_stock", p, {"stock": 5}, p).events]
    g.ex.services = services
    g.ex._dispatch_events(events, limit=1)
    assert len(g.shop.acts) == 1 and waiting_effects(g.ex.store, "P-3")
    resolve_unknown(g.ex, g.b, g.up)
    assert len(g.shop.acts) == 2


def test_a_never_sent_call_of_a_tool_that_is_gone_is_settled_too(tmp_path):
    g = gate(tmp_path, by_link)
    marked(g)
    killed(g, "P-1", 5, "a")
    del kernel.UPSTREAM_SERVICES["mcp:set_stock"]
    assert resolve_unknown(g.ex, g.b, g.up)["did_not_happen"][0]["code"] == "never-sent"
    assert g.ex.submit("t-dana", "retire", "P-1", {}, "r").ok


def test_a_call_a_look_set_off_is_not_taken_for_the_next_command_s(tmp_path):
    g = gate(tmp_path, by_link)
    marked(g)
    killed(g, "P-1", 5, "a")
    from toprope.handoff import unsent_effects
    g.ex._mine = set(unsent_effects(g.ex.store, "P-1"))
    assert send(g, "P-1")[0].held
