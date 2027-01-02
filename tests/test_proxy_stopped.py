"""A proxy that stopped in a command starts again and goes on (#385, #390, ADR-0075)."""
import pytest

from toprope.exec import Execution
from toprope.handoff import effect_id
from toprope.proxy import one_call, resolve_unknown
from toprope.store import open_store
from toprope.types import Outcome

from test_proxy_batch import gate, many, names
from test_proxy_calls import IDS, Gate, _no_leftover_tools, domain, tools, with_timer  # noqa: F401  (a fixture)
from test_proxy_limits import fixtures
from test_proxy_parallel import Rig


class Stopped(BaseException):
    """The process is gone: nothing after it runs, not even what releases a key."""


def stops(monkeypatch, store, method, when=lambda *a: True):
    """`store` stops its process at the first `method` that `when` picks. What came before it is kept."""
    with monkeypatch.context() as m:
        real = getattr(store, method)

        def stop(*args):
            if when(*args):
                m.setattr(store, "release", lambda key: None)
                raise Stopped
            return real(*args)
        m.setattr(store, method, stop)
        yield


def stopped(monkeypatch, r, method, act, when=lambda *a: True):
    """A proxy on the rig's store takes `act(execution)` and stops in `method`."""
    s = r.proxy()
    for _ in stops(monkeypatch, s.ex.store, method, when):
        with pytest.raises(Stopped), one_call(s.ex, s.lock) as ex:
            act(ex)


def sets(stock, key="proxy:k"):
    return lambda ex: ex.submit("t-dana", "set_stock", "P-1", {"stock": stock}, key)


def on(stream):
    return lambda s, *a: s == stream


# -- it starts ------------------------------------------------------------------------------------------
def test_it_starts_with_an_actor_rule_that_has_a_condition(tmp_path):
    def some(raw):
        raw["actions"]["set_stock"]["actor"] = [{"role": "support", "where": "target.stock < 100"}]
    g = Gate(tmp_path, d=domain(some))
    assert g.problems == [] and g.call("set_stock", product="P-1", stock=12)[0] == "ok"


# -- a command it stopped in ------------------------------------------------------------------------------
@pytest.mark.parametrize("method", ["append", "remember"])
def test_a_call_it_stopped_before_sending_is_sent_once_when_asked_again(tmp_path, monkeypatch, method):
    r = Rig(tmp_path)
    stopped(monkeypatch, r, method, sets(12))
    assert r.shop.acts == []
    assert r.set("P-1", 12, "k")[0] == "ok" and r.set("P-1", 12, "k")[0] == "ok"
    assert r.shop.acts == [("set", "P-1", 12)]


def test_what_it_had_allowed_is_the_outcome_it_would_have_had(tmp_path, monkeypatch):
    r = Rig(tmp_path, lambda raw: (fixtures(raw), raw["actions"]["set_stock"].update(records_decision=True)))
    whole = r.g.ex.submit("t-dana", "set_stock", "P-2", {"stock": 12}, "proxy:k")
    stopped(monkeypatch, r, "remember", lambda ex: ex.submit("t-dana", "set_stock", "P-1", {"stock": 12}, "proxy:k"))
    s = r.proxy()
    with one_call(s.ex, s.lock) as ex:
        out = ex.submit("t-dana", "set_stock", "P-1", {"stock": 12}, "proxy:k")
    assert (out.status, [e.type for e in out.events]) == (whole.status, [e.type for e in whole.events])
    assert len(out.events) == 3 and {**out.state, "id": "P-2"} == whole.state
    assert s.ex.store.kept(("dana", "set_stock", "P-1", "proxy:k")) == Outcome(out.status, None, None, out.state, out.events)


def test_resolve_settles_it_and_asking_again_is_told_so(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    assert r.set("P-2", 3)[0] == "ok"                          # the store knows that calls are marked when sent
    stopped(monkeypatch, r, "remember", sets(12))
    assert [e["code"] for e in r.resolve()["did_not_happen"]] == ["never-sent"]
    status, text = r.set("P-1", 12, "k")
    assert status == "error" and "before it sent this call" in text and r.shop.acts == [("set", "P-2", 3)]


def test_another_action_under_the_same_key_is_not_taken_for_it(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    stopped(monkeypatch, r, "append", sets(12))
    s = r.proxy()
    with one_call(s.ex, s.lock) as ex:
        assert ex.submit("t-dana", "retire", "P-1", {}, "proxy:k").ok
        out = ex.submit("t-dana", "set_stock", "P-1", {"stock": 12}, "proxy:k")
    assert out.code == "matrix" and r.shop.acts == [("retire", "P-1")]


def test_one_an_older_version_may_have_recorded_is_left_to_the_caller(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    r.g.ex.submit("t-dana", "set_stock", "P-1", {"stock": 11}, "proxy:j")       # no gate: written without its key
    stopped(monkeypatch, r, "append", sets(12))
    status, text = r.set("P-1", 12, "k")
    assert status == "error" and "nothing says whether P-1 was changed" in text and "new idempotency key" in text
    assert r.set("P-1", 12, "k2")[0] == "ok" and r.shop.acts == [("set", "P-1", 11), ("set", "P-1", 12)]


def test_an_approval_it_stopped_after_is_still_one(tmp_path, monkeypatch):
    def two(raw):
        fixtures(raw)
        raw["actions"]["set_stock"]["approvals"] = {"from_role": "support", "count": 2}
    r = Rig(tmp_path, two)
    stopped(monkeypatch, r, "remember", sets(12))
    status, text = r.set("P-1", 12, "k")
    assert status == "error" and "Approval of set_stock recorded for dana" in text
    assert [e.kind for e in r.g.ex.store.read("P-1")].count("approval") == 1


def moves(raw):
    """`freeze` moves a product on and calls nothing; `expire` is a timer's, and ends the stage it waits in."""
    fixtures(raw)
    raw["actions"]["freeze"] = {"description": "Stop it.", "actor": ["support"], "target": "Product", "effects": []}
    raw["actions"]["expire"] = {"description": "Retire it.", "actor": ["system"], "target": "Product",
                                "effects": [{"call": "mcp:retire", "with": {"product": "target.id"}, "reply": "retired"}]}
    for stage, cells in raw["transitions"]["Product"]["matrix"].items():
        cells.update({"freeze": "retired", "expire": "retiring"} if stage == "live" else {"freeze": "n/a", "expire": "n/a"})


@pytest.mark.parametrize("method", ["remember", "append"])
def test_an_unsent_call_is_not_sent_once_the_object_moved_on(tmp_path, monkeypatch, method):
    r = Rig(tmp_path, moves)
    stopped(monkeypatch, r, method, sets(12), lambda s, *a: method == "remember" or s.startswith("effect:"))
    s = r.proxy()
    with one_call(s.ex, s.lock) as ex:
        assert ex.submit("t-dana", "freeze", "P-1", {}, "proxy:f").ok
    status, text = r.set("P-1", 12, "k")
    assert status == "error" and "P-1 moved on" in text and r.shop.acts == []


def test_an_error_after_it_was_recorded_does_not_record_it_twice(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    s = r.proxy()
    real = s.ex.store.append

    def append(stream, *a):
        out = real(stream, *a)
        if stream == "P-1":
            raise KeyboardInterrupt
        return out
    s.ex.store.append = append
    with pytest.raises(KeyboardInterrupt), one_call(s.ex, s.lock) as ex:
        sets(12)(ex)
    assert r.set("P-1", 12, "k")[0] == "ok" and r.shop.acts == [("set", "P-1", 12)]
    assert [e.type for e in r.g.ex.store.read("P-1")].count("ProductSetStock") == 1


# -- a timer, and a reaction ------------------------------------------------------------------------------
@pytest.mark.parametrize("method", ["append", "remember"])
def test_a_timer_it_stopped_in_fires_once(tmp_path, monkeypatch, method):
    r = Rig(tmp_path, lambda raw: (fixtures(raw), with_timer(raw)))
    stopped(monkeypatch, r, method, lambda ex: ex.tick())
    s = r.proxy()
    for _ in range(2):
        with one_call(s.ex, s.lock) as ex:
            assert {x["status"] for x in ex.tick()} == {"ok"}
    assert r.shop.acts.count(("set", "P-1", 15)) == 1


@pytest.mark.parametrize("method", ["remember", "append"])
def test_a_timer_it_stopped_in_goes_on_though_the_object_moved(tmp_path, monkeypatch, method):
    def edit(raw):
        moves(raw)
        raw["timers"] = {"old": {"on": "Product", "in_state": "live", "after": {"minutes": 0}, "do": "expire"}}
    r = Rig(tmp_path, edit)
    stopped(monkeypatch, r, method, lambda ex: ex.tick(), lambda s, *a: method == "remember" or s.startswith("effect:"))
    s = r.proxy()
    for _ in range(2):
        with one_call(s.ex, s.lock) as ex:
            ex.tick()
    assert sorted(r.shop.acts) == [("retire", p) for p in ("P-1", "P-2", "P-3")]


def follows(raw):
    """Once P-1's stock is set, P-2's is filled up."""
    fixtures(raw)
    raw["links"] = {**raw.get("links", {}), "next": {"from": "Product", "to": "Product", "cardinality": "many-to-one"}}
    raw["actions"]["set_stock"]["effects"].insert(0, {"set": {"target.stock": "params.stock"}})
    raw["reactions"] = {"follow": {"on": "Product", "when": "new.stock == 0", "do": "restock", "to": "next"}}
    next(f["Product"] for f in raw["world"]["fixtures"] if f.get("Product", {}).get("id") == "P-1")["next"] = "P-2"


@pytest.mark.parametrize("method", ["append", "remember"])
def test_a_reaction_it_stopped_in_is_taken_when_its_call_is_asked_again(tmp_path, monkeypatch, method):
    r = Rig(tmp_path, follows)
    at = on("P-2") if method == "append" else lambda key, out: key[1] == "restock"
    stopped(monkeypatch, r, method, sets(0), at)
    assert r.set("P-1", 0, "k")[0] == "ok" and r.set("P-1", 0, "k")[0] == "ok"
    assert sorted(r.shop.acts) == [("set", "P-1", 0), ("set", "P-2", 15)]


@pytest.mark.parametrize("method", ["append", "remember"])
def test_a_held_reaction_it_stopped_in_is_taken_by_the_next_look(tmp_path, monkeypatch, method):
    r = Rig(tmp_path, follows)
    store, real = r.g.ex.store, r.g.up.call
    r.g.up.call = lambda tool, args: (_ for _ in ()).throw(TimeoutError("no answer"))
    assert r.set("P-2", 7)[0] == "error"                       # P-2 has an open call, so the reaction is held
    r.g.up.call = real
    assert r.set("P-1", 0, "k")[0] == "ok"
    assert [a.type for a in store.read_attempts("P-1")] == ["ReactionHeld"]
    at = ((lambda s, v, evs: s == "P-2" and any(e.type == "EffectRequested" for e in evs)) if method == "append"
          else lambda key, out: key[1] == "restock")
    stopped(monkeypatch, r, method, lambda ex: resolve_unknown(ex, r.g.b, ex.services.upstream), at)
    s = r.proxy()
    for _ in range(2):
        with one_call(s.ex, s.lock) as ex:
            ex.tick()
    assert r.shop.acts.count(("set", "P-2", 15)) == 1


# -- many calls in one request -----------------------------------------------------------------------------
def test_a_call_that_was_never_sent_stops_the_list_when_it_gets_no_answer(tmp_path):
    g = gate(tmp_path, store=f"sqlite:{tmp_path / 'gate.db'}")
    unsent = Execution(g.d, open_store(f"sqlite:{tmp_path / 'gate.db'}"), IDS)           # it stopped before it sent it
    assert unsent.submit("t-dana", "set_stock", "P-1", {"stock": 1}, "proxy:a").ok
    g.lose("set_stock", acts=False, reads=True)
    got = g.call("set_stock_batch", calls=[{"product": "P-1", "stock": 1, "idempotency_key": "a"},
                                           {"product": "P-2", "stock": 2}])[1]
    assert (names(got, "unknown"), names(got, "not_tried")) == (["P-1"], ["P-2"])
    [e] = [e for e in g.ex.store.read("P-1") if e.type == "EffectRequested"]
    assert g.events(effect_id(e)) == ["EffectSent", "EffectUnknown"]
    g.back()
    assert names(many(g, ("P-2", 2)), "done") == ["P-2"]


def test_a_call_nothing_can_be_said_of_does_not_stop_the_list(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    r.g.b.tools["set_stock"].batch = True
    r.g.ex.submit("t-dana", "set_stock", "P-1", {"stock": 11}, "proxy:j")       # no gate: written without its key
    stopped(monkeypatch, r, "append", sets(12))
    r.g.server = r.proxy()
    got = r.g.call("set_stock_batch", calls=[{"product": "P-1", "stock": 12, "idempotency_key": "k"}, {"product": "P-2", "stock": 2}])[1]
    assert (names(got, "unknown"), names(got, "done")) == (["P-1"], ["P-2"])
