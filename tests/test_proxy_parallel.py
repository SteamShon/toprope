"""Calls that go beside each other: the store is let go while the upstream works (ADR-0074 stage 2b)."""
import asyncio
import os
import subprocess
import sys
import threading
import time

import pytest
import yaml
from mcp import Client

from toprope.exec import Execution
from toprope.handoff import open_effects
from toprope.proxy import (Binding, StillRunning, StoreLock, Ticker, UpstreamServices, build_proxy, one_call, resolve_drift,
                           resolve_unknown, resolve_unknown_by_person)
from toprope.store import open_store

from test_proxy_calls import IDS, Gate, Shop, _no_leftover_tools, domain, tools  # noqa: F401  (a fixture)
from test_proxy_limits import LIMIT, both_empty, by_link, chained, fixtures


class Rig:
    """Proxies on one store. A call on a product in `slow` stays in the server until `go(product)`."""

    def __init__(self, tmp_path, edit=fixtures, parallel=True, load=False, proxies=1):
        shop = Shop()
        shop.products |= {i: {"stage": "live", "stock": 10} for i in ("P-2", "P-3")}
        t = tools()
        if not load:
            del t["set_stock"]["load"]
        self.store = f"sqlite:{tmp_path / 'gate.db'}"
        self.g = Gate(tmp_path, shop, domain(edit), t, store=self.store)
        assert not self.g.problems, self.g.problems
        self.g.b.upstream["parallel"] = parallel
        self.shop, self.inside, self.let, self.most, self.now = shop, {}, {}, 0, 0
        self.count, real = threading.Lock(), self.g.up.call

        def call(tool, args):
            if tool != "set_stock":
                return real(tool, args)
            with self.count:
                self.now += 1
                self.most = max(self.most, self.now)
            try:
                if (p := args["product"]) in self.let:
                    self.inside[p].set()
                    assert self.let[p].wait(20)
                return real(tool, args)
            finally:
                with self.count:
                    self.now -= 1
        self.g.up.call = call
        self.servers = [self.proxy() for _ in range(proxies)]

    def proxy(self, wait=10.0):
        ex = Execution(self.g.d, open_store(self.store), IDS, services=UpstreamServices(self.g.up))
        lock = StoreLock(self.store)
        lock.wait = wait
        server = build_proxy(ex, self.g.b, self.g.up, lambda: "t-dana", lock=lock)
        server.ex, server.lock = ex, lock
        return server

    def slow(self, *products):
        for p in products:
            self.inside[p], self.let[p] = threading.Event(), threading.Event()

    def go(self, product):
        self.let[product].set()

    def set(self, product, stock, key=None, server=None):
        async def run():
            async with Client(server or self.servers[0]) as c:
                r = await c.call_tool("set_stock", {"product": product, "stock": stock, **({"idempotency_key": key} if key else {})})
                return ("error" if r.is_error else "ok"), str(r.content[0].text if r.content else "")
        return asyncio.run(run())

    def start(self, *args, **kw):
        return later(lambda: self.set(*args, **kw))

    def running(self, product, stock, **kw):
        """A call that is in the server now."""
        self.slow(product)
        t = self.start(product, stock, **kw)
        assert self.inside[product].wait(10)
        return t

    def resolve(self, server=None):
        s = server or self.servers[0]
        with one_call(s.ex, s.lock) as ex:
            return resolve_unknown(ex, self.g.b, ex.services.upstream)

    def decide(self, eid, happened, wait=10.0):
        ex = Execution(self.g.d, open_store(self.store), IDS)
        lock = StoreLock(self.store)
        with lock.gate() as ex.gate:
            ex.wait = wait
            return resolve_unknown_by_person(ex, eid, happened, IDS.resolve("t-dana"))


def later(f):
    out = []

    def run():
        try:
            out.append(f())
        except Exception as e:      # noqa: BLE001 - handed to the test
            out.append(e)
    t = threading.Thread(target=run)
    t.start()

    def end():
        t.join(30)
        assert out, "still going"
        return out[0]
    end.done = lambda: bool(out)
    return end


# -- beside each other, or one at a time --------------------------------------------------------------
@pytest.mark.parametrize("proxies", [1, 2])
def test_calls_on_two_objects_are_in_the_server_at_once_when_it_takes_several(tmp_path, proxies):
    r = Rig(tmp_path, proxies=proxies)
    first = r.running("P-1", 1)
    second = r.running("P-2", 2, server=r.servers[-1])
    r.go("P-2")
    assert second()[0] == "ok" and not first.done()                 # the later one is answered while the first goes on
    r.go("P-1")
    assert first()[0] == "ok" and r.most == 2


def test_one_agent_s_calls_go_beside_each_other_too(tmp_path):
    r = Rig(tmp_path)
    r.slow("P-1", "P-2")

    async def both():
        async with Client(r.servers[0]) as c:
            calls = [asyncio.create_task(c.call_tool("set_stock", {"product": p, "stock": 1})) for p in ("P-1", "P-2")]
            for p in ("P-1", "P-2"):
                assert await asyncio.to_thread(r.inside[p].wait, 10)
            r.go("P-1"), r.go("P-2")
            return [x.is_error for x in await asyncio.gather(*calls)]
    assert asyncio.run(both()) == [False, False]


def test_without_parallel_calls_go_one_at_a_time_across_proxies(tmp_path):
    r = Rig(tmp_path, parallel=False, proxies=2)
    first = r.running("P-1", 1)
    second = r.start("P-2", 2, server=r.servers[1])
    time.sleep(0.4)
    assert not second.done() and r.shop.acts == []
    r.go("P-1")
    assert first()[0] == second()[0] == "ok" and r.most == 1


def test_a_call_that_waited_long_enough_says_so_and_can_be_asked_again(tmp_path):
    for parallel, product in ((False, "P-2"), (True, "P-1")):
        (d := tmp_path / str(parallel)).mkdir()
        r = Rig(d, parallel=parallel)
        first = r.running("P-1", 1)
        status, text = r.set(product, 2, "k", server=r.proxy(wait=0.2))
        assert status == "error" and "still running" in text and "with the same key" in text
        r.go("P-1")
        assert first()[0] == "ok"
        assert r.set(product, 2, "k")[0] == "ok"
        assert [a[1:] for a in r.shop.acts] == [("P-1", 1), (product, 2)]
        from toprope import kernel
        kernel.UPSTREAM_SERVICES.clear()


def test_parallel_is_said_in_the_binding_and_not_for_a_screen(tmp_path):
    f = tmp_path / "b.yaml"

    def load(**up):
        f.write_text(yaml.safe_dump({"upstream": {"command": ["x"], **up}, "tools": tools()}))
        return Binding.load(f)
    assert load().parallel is False and load(parallel=True).parallel is True
    assert load().digest != load(parallel=True).digest              # so a person confirms it
    for bad in ({"parallel": "yes"}, {"parallel": True, "screen": True}):
        with pytest.raises(SystemExit, match="Fix: write `parallel: true` only for a server"):
            load(**bad)


# -- the same object ----------------------------------------------------------------------------------
@pytest.mark.parametrize("parallel", [False, True])
def test_a_second_call_on_the_object_is_decided_after_the_first_ended(tmp_path, parallel):
    def once(raw):                                                   # what the first call's reply records refuses it
        by_link(raw)
        raw["actions"]["set_stock"]["preconditions"] = [{"id": "stocked", "check": "target.stock != 0", "reason": "It is empty."}]
    r = Rig(tmp_path, once, parallel=parallel, proxies=2)
    first = r.running("P-1", 0)
    second = r.start("P-1", 5, server=r.servers[1])
    time.sleep(0.3)
    r.go("P-1")
    assert first()[0] == "ok"
    status, text = second()
    assert status == "error" and "It is empty" in text and len(r.shop.acts) == 1


@pytest.mark.parametrize("parallel", [False, True])
def test_the_same_call_asked_twice_at_once_is_sent_once(tmp_path, parallel):
    r = Rig(tmp_path, parallel=parallel, proxies=2)
    first = r.running("P-1", 4, key="k")
    second = r.start("P-1", 4, key="k", server=r.servers[1])
    time.sleep(0.3)
    r.go("P-1")
    assert first()[0] == second()[0] == "ok" and len(r.shop.acts) == 1


# -- a call still going is not one whose process stopped ------------------------------------------------
def test_resolve_leaves_a_call_that_is_still_going_alone(tmp_path):
    r = Rig(tmp_path, proxies=2)
    first = r.running("P-1", 4)
    report = r.resolve(r.servers[1])
    assert [x["why"] for x in report["still_unknown"]] == ["another call on it is still running"]
    assert report["did_not_happen"] == report["happened"] == []
    r.go("P-1")
    assert first()[0] == "ok" and len(r.shop.acts) == 1 and open_effects(r.g.ex.store, "P-1") == []


def test_resolve_does_not_settle_a_call_that_is_about_to_be_sent(tmp_path):
    r = Rig(tmp_path, proxies=2)
    assert r.set("P-3", 1)[0] == "ok"                                # so an unmarked call is known not to be an old version's
    ex, lock = r.servers[0].ex, r.servers[0].lock
    ready, on = threading.Event(), threading.Event()
    make = ex.for_call

    def for_call(gate):
        one = make(gate)

        def before_send(p, read):                                    # as when a screen is read just before the call
            with gate.away():
                ready.set()
                on.wait(10)
            return None, None
        one.before_send = before_send
        return one
    ex.for_call = for_call
    first = r.start("P-1", 4)
    assert ready.wait(10)
    assert r.resolve(r.servers[1])["did_not_happen"] == []
    on.set()
    assert first()[0] == "ok" and [a[1] for a in r.shop.acts] == ["P-3", "P-1"]


@pytest.mark.parametrize("parallel", [False, True])
def test_a_person_s_decision_waits_for_the_call_to_end(tmp_path, parallel):
    r = Rig(tmp_path, parallel=parallel)
    first = r.running("P-1", 4)
    [eid] = open_effects(open_store(r.store), "P-1")
    with pytest.raises(StillRunning, match="still running. Fix: decide once it has ended"):
        r.decide(eid, False, wait=0.1)
    decided = later(lambda: r.decide(eid, False))
    time.sleep(0.2)
    r.go("P-1")
    assert first()[0] == "ok"
    assert isinstance(decided(), LookupError)                        # it ended, and is no longer unknown


def test_a_process_that_died_in_its_call_holds_nothing(tmp_path):
    r = Rig(tmp_path, load=True)
    code = f"""
import os, sys
sys.path[:0] = {[os.path.dirname(__file__)]!r}
from pathlib import Path
from test_proxy_parallel import Rig
r = Rig(Path({str(tmp_path / 'other')!r}))
r.store = {r.store!r}
r.g.up.call = lambda tool, args: (print("in", flush=True), __import__("time").sleep(60))
r.set("P-1", 7, server=r.proxy())
"""
    (tmp_path / "other").mkdir()
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "in"
        assert r.resolve()["still_unknown"]
        assert "still running" in r.set("P-1", 8, server=r.proxy(wait=0.2))[1]
    finally:
        p.kill()
        p.wait()
    assert r.resolve()["did_not_happen"][0]["object"] == "P-1"
    assert r.set("P-1", 8)[0] == "ok"


# -- several objects ------------------------------------------------------------------------------------
def test_a_limit_over_two_objects_counts_a_call_that_is_still_going(tmp_path):
    r = Rig(tmp_path, by_link, proxies=2)                            # P-2 may be emptied only while P-1 is not
    first = r.running("P-1", 0)
    status, text = r.set("P-2", 0, "k", server=r.servers[1])
    assert status == "error" and "may still be running" in text and r.shop.acts == []
    r.go("P-1")
    assert first()[0] == "ok"
    assert "already empty" in r.set("P-2", 0, "k")[1] and [a[1] for a in r.shop.acts] == ["P-1"]


def crossed(raw):
    """What P-1's reply records refills P-2, and the other way around."""
    both_empty(raw, "target.stock == 0", of={"P-1": "P-2", "P-2": "P-1"}, peer={})
    raw["actions"]["restock"].update(preconditions=[], effects=[{**raw["actions"]["restock"]["effects"][0],
                                                                 "with": {"product": "target.id", "stock": "15"}}])


def test_two_calls_whose_replies_want_each_other_s_object_both_end(tmp_path):
    r = Rig(tmp_path, crossed)
    a, b = r.running("P-1", 0), r.running("P-2", 0)
    restocked = threading.Barrier(2, timeout=5)
    real = r.g.up.call

    def call(tool, args):
        out = real(tool, args)
        if args.get("stock") == 0:
            restocked.wait()                                         # both replies come while both objects are held
        return out
    r.g.up.call = call
    began = time.monotonic()
    r.go("P-1"), r.go("P-2")
    assert a()[0] == b()[0] == "ok"
    assert time.monotonic() - began < 5                              # neither waited for the other's object
    r.resolve()
    assert sorted(r.shop.acts) == [("set", "P-1", 0), ("set", "P-1", 15), ("set", "P-2", 0), ("set", "P-2", 15)]


def test_a_reaction_on_an_object_in_use_is_taken_after_it(tmp_path):
    r = Rig(tmp_path, chained)
    other = r.running("P-2", 3)
    first = r.running("P-1", 0)
    r.go("P-1")
    time.sleep(0.3)
    assert [a[1] for a in r.shop.acts] == ["P-1"]
    r.go("P-2")
    assert other()[0] == first()[0] == "ok"
    assert [a[1:] for a in r.shop.acts] == [("P-1", 0), ("P-2", 3), ("P-2", 15)]


def test_a_tick_passes_over_an_object_in_use(tmp_path):
    def timed(raw):
        fixtures(raw)
        raw["timers"] = {"refill": {"on": "Product", "in_state": "live", "after": {"days": 0}, "do": "restock"}}
    r = Rig(tmp_path, timed)
    first = r.running("P-1", 4)
    s = r.proxy()
    report = Ticker(s.ex, 60, lock=s.lock).once()
    assert [(x["object"], x["status"]) for x in report if x["object"] == "P-1"] == [("P-1", "denied")]
    r.go("P-1")
    assert first()[0] == "ok"
    assert {x["object"]: x["status"] for x in Ticker(s.ex, 60, lock=s.lock).once()}["P-1"] == "ok"


def test_a_tick_lets_each_object_go_before_the_next(tmp_path):
    def timed(raw):
        fixtures(raw)
        raw["timers"] = {"refill": {"on": "Product", "in_state": "live", "after": {"days": 0}, "do": "restock"}}
    r = Rig(tmp_path, timed)
    r.slow("P-2")
    s = r.proxy()
    tick = later(Ticker(s.ex, 60, lock=s.lock).once)
    assert r.inside["P-2"].wait(10)
    assert r.set("P-1", 4, server=r.proxy(wait=0.2))[0] == "ok"
    r.go("P-2")
    assert {x["status"] for x in tick()} == {"ok"}


def test_an_object_is_held_past_a_reaction_its_action_set_off(tmp_path):
    def edit(raw):                                                   # `asked` sets a reaction off before the call is sent
        both_empty(raw, "target.asked", of={"P-2": "P-1", "P-3": "P-1"}, peer={})
        raw["objects"]["Product"]["properties"]["asked"] = {"type": "boolean", "optional": True}
        raw["actions"]["set_stock"]["effects"].insert(0, {"set": {"target.asked": True}})
    r = Rig(tmp_path, edit)
    assert r.set("P-2", 1)[0] == "ok"                                # so an unmarked call is known not to be an old version's
    r.slow("P-3")
    first = r.start("P-1", 4)
    assert r.inside["P-3"].wait(10)                                  # the reactions' calls go first; P-1's is not sent yet
    assert r.resolve()["did_not_happen"] == []
    r.go("P-3")
    assert first()[0] == "ok" and [a[1] for a in r.shop.acts] == ["P-2", "P-2", "P-3", "P-1"]


def test_a_call_that_waited_holds_its_object_while_it_is_sent(tmp_path):
    r = Rig(tmp_path, chained)
    real = r.g.up.call
    r.g.up.call = lambda tool, args: (_ for _ in ()).throw(TimeoutError()) if tool == "set_stock" else real(tool, args)
    assert r.set("P-1", 0)[0] == "error"
    r.g.up.call = real
    [eid] = open_effects(open_store(r.store), "P-1")
    r.decide(eid, True)                                              # sets a call on P-2 off, and has no server to send it to
    r.slow("P-2")
    sent = later(r.resolve)
    assert r.inside["P-2"].wait(10)
    report = r.resolve()
    assert [x["why"] for x in report["still_unknown"]] == ["another call on it is still running"]
    r.go("P-2")
    assert sent()["sent"][0]["object"] == "P-2" and len(r.shop.acts) == 1


def test_a_drift_is_not_decided_while_a_call_on_the_object_runs(tmp_path):
    r = Rig(tmp_path)
    first = r.running("P-1", 4)
    ex, lock = Execution(r.g.d, open_store(r.store), IDS), StoreLock(r.store)
    with lock.gate() as ex.gate, pytest.raises(StillRunning, match="a call on P-1 is still running"):
        resolve_drift(ex, "P-1", "gate", IDS.resolve("t-dana"))
    r.go("P-1")
    assert first()[0] == "ok"


def test_what_is_known_during_a_call_is_its_own(tmp_path):
    ex = Rig(tmp_path).servers[0].ex
    ex._dispatching, ex._reaction_depth, ex.readings = True, 2, {("P-1", "get_product"): 1}
    ex._mine.add("a"), ex._settling.add("b"), ex._noted.append(("r", "s", "k")), ex.services.last.update(k=1)
    one = ex.for_call(None)
    assert (one._dispatching, one._reaction_depth, one._noted, one._mine, one._settling, one.readings, one.services.last) == (
        False, 0, [], set(), set(), {}, {})
    one._mine.add("c"), one._settling.add("d")
    assert (ex._mine, ex._settling) == ({"a"}, {"b"})


# -- what is read of the server -------------------------------------------------------------------------
def test_a_page_read_while_the_gate_s_record_moved_is_read_again(tmp_path):
    r = Rig(tmp_path, load=True)
    s, moved, real = r.servers[0], [], r.g.up.call

    def call(tool, args):
        res = real(tool, args)
        if tool == "get_product" and not moved:                      # another process records something after the page was read
            moved.append(1)
            r.shop.products["P-1"]["stock"] = 77
            from toprope.semantics.model import SYSTEM
            from toprope.types import Event
            r.g.ex.store.append("P-1", r.g.ex.store.version("P-1"), [Event(
                "ProductReadFromServer", "P-1", "Product", at=r.g.ex.clock(), actor=SYSTEM.ref(),
                payload={"changes": {"stock": 77}, "params": {}, "action": None}, domain_version=1)])
        return res
    r.g.up.call = call
    assert r.set("P-1", 4)[0] == "ok"
    assert [e.payload["changes"] for e in s.ex.history("P-1") if e.type == "ProductReadFromServer"] == [{"stock": 77}]
    assert r.shop.reads == ["P-1", "P-1"]


def test_many_calls_at_once_keep_every_rule(tmp_path):
    """Three proxies, one resolver and a ticker on three products, of which one may be empty at a time."""
    def limit(raw):
        by_link(raw)
        raw["links"]["other"] = dict(raw["links"]["peer"])
        raw["actions"]["set_stock"]["preconditions"] = [
            {"id": "one-empty", "check": "target.peer.stock != 0 and target.other.stock != 0", "reason": LIMIT}]
        fixtures(raw, peer={"P-1": "P-2", "P-2": "P-3", "P-3": "P-1"}, other={"P-1": "P-3", "P-2": "P-1", "P-3": "P-2"})
    r = Rig(tmp_path, limit, proxies=3)
    stop = time.monotonic() + 4

    def agent(n):
        i = 0
        while time.monotonic() < stop:
            i += 1
            r.set(f"P-{(n * i) % 3 + 1}", 0, f"{n}/{i}", server=r.servers[n - 1])

    def looker():
        while time.monotonic() < stop:
            r.resolve(r.proxy())
    ends = [later(lambda n=n: agent(n)) for n in (1, 2, 3)] + [later(looker)]
    bad = [e for x in ends if (e := x()) is not None]
    assert bad == []
    empty = {a[1] for a in r.shop.acts}
    assert len(empty) == 1 and not r.resolve()["still_unknown"]
