"""An upstream that works a system's screen: only a read-back settles its calls (ADR-0074 §3, §7)."""
from datetime import timedelta

import pytest
import yaml
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from test_proxy_calls import EX, IDS, Gate, _no_leftover_tools, domain, with_timer  # noqa: F401
from toprope.proxy import (Binding, Ticker, Upstream, check, confirm_binding, register,
                           resolve_unknown_by_person, unknown_effects)

DANA = IDS.resolve("t-dana")


class Console:
    """An executor in front of a console. `does` is what a run really does, `says` what it answers."""

    def __init__(self):
        self.products = {"P-1": {"stage": "live", "stock": 10, "title": "Tent"}}
        self.runs, self.reads, self.shown = [], 0, None
        self.does = lambda p, stock: p.update(stock=stock)
        self.says = lambda: {"done": True}
        self.m = MCPServer(name="console")

        def run(act):
            self.runs.append(act)
            self.does(self.products[act[1]], act[2])
            out = self.says()
            if isinstance(out, dict):
                return CallToolResult(content=[TextContent(type="text", text="ran")], structured_content=out)
            return CallToolResult(content=[TextContent(type="text", text=out)], is_error=True)

        @self.m.tool()
        def set_stock(product: str, stock: int) -> CallToolResult:
            return run(("set", product, stock))

        @self.m.tool()
        def retire(product: str) -> CallToolResult:
            return run(("retire", product, None))

        @self.m.tool(annotations={"readOnlyHint": True})
        def get_product(product: str) -> dict:
            self.reads += 1
            return {"id": product, **(self.shown or self.products)[product]}

        @self.m.tool(annotations={"readOnlyHint": True})
        def list_products() -> dict:
            return {"items": [{"id": i, **p} for i, p in self.products.items()]}

    def late(self):
        """The console goes on showing what it shows now."""
        self.shown = {k: dict(v) for k, v in self.products.items()}


def bound(**read_back):
    stock = {"stock": "integer"}                 # what the reply may take: for a screen, from the read-back
    return {"set_stock": {"action": "set_stock", "target": "product", "load": "get_product", "result": stock, "read_back": {
                "tool": "get_product", "done": "answer.stock == params.stock", "unchanged": ["title"],
                "settle_after": "2m", **read_back}},
            "retire": {"action": "retire", "target": "product", "load": "get_product", "result": stock, "read_back": {
                "tool": "get_product", "done": "answer.stage == 'retired'"}},
            "get_product": {"read": True}, "list_products": {"read": True}}


def console_domain(edit=None):
    def without_create(raw):
        del raw["actions"]["create"], raw["actions"]["made"]
        for row in raw["transitions"]["Product"]["matrix"].values():
            row.pop("made")
        raw["actions"]["stocked"]["params"] = {"ok": {"type": "boolean"}, "stock": {"type": "integer", "optional": True}}
        raw["actions"]["stocked"]["effects"] = [{"set": {"target.stock": "params.stock"}}]
        for reply in ("stocked", "retired"):
            raw["actions"][reply]["preconditions"] = [
                {"id": "changed", "check": "params.ok == true", "reason": "The console did not change."}]
        if edit:
            edit(raw)
    return domain(without_create)


def write(f, tools=None, **upstream):
    f.write_text(yaml.safe_dump({"upstream": {"command": ["x"], "screen": True, **upstream}, "tools": tools or bound()}))
    return f


class Screen(Gate):
    def __init__(self, tmp_path, tools=None, edit=None, shop=None):
        import test_proxy_calls as t
        load, t.Binding = t.Binding, type("B", (), {"load": lambda f: self._load(f, tools)})
        try:
            super().__init__(tmp_path, shop=shop or Console(), d=console_domain(edit), tools_=tools or bound())
        finally:
            t.Binding = load
        self.late_by = timedelta(0)
        clock = self.ex.clock
        self.ex.clock = lambda: clock() + self.late_by

    def _load(self, f, tools):
        confirm_binding(write(f, tools), DANA, terms="https://console.example/terms §4")
        return Binding.load(f)

    def set(self, stock, key=None):
        return self.call("set_stock", key, product="P-1", stock=stock)

    def open(self):
        return unknown_effects(self.ex, "P-1")

    def stock(self):
        return self.ex.state("P-1")["stock"]


@pytest.fixture
def g(tmp_path):
    s = Screen(tmp_path)
    assert s.problems == []
    return s


# -- what a read-back settles ------------------------------------------------------------------------
def test_a_change_the_system_shows_is_recorded_from_what_was_read(g):
    g.shop.says = lambda: {"stock": 999, "note": "all good"}            # not what the page shows
    assert g.set(15) == ("ok", {"stock": 15})
    assert g.stock() == 15 and g.open() == [] and g.shop.reads == 2     # one read before, one after


def test_a_success_that_changed_nothing_is_not_recorded_as_done(g):
    g.shop.does = lambda p, stock: None
    status, text = g.set(15)
    assert status == "error" and "not confirmed" in text and "do not send it again" in text
    [eid] = g.open()
    assert g.stock() == 10 and g.events(eid) == ["EffectSent", "EffectUnknown"]
    assert "2m" in g.resolve()["still_unknown"][0]["why"]               # the console may be slow to show it
    g.late_by = timedelta(minutes=3)
    [r] = g.resolve()["did_not_happen"]
    assert r["effect"] == eid and g.stock() == 10 and g.open() == []
    g.shop.does = lambda p, stock: p.update(stock=stock)
    assert g.set(15, "again")[0] == "ok" and len(g.shop.runs) == 2


def test_what_the_system_already_shows_is_not_sent(g):
    status, text = g.set(10)
    assert status == "error" and "already showed this" in text
    assert g.shop.runs == [] and g.open() == []
    assert g.set(15)[0] == "ok"                                         # and nothing is held


def test_an_error_after_the_submit_is_read_back_not_believed(g):
    g.shop.says = lambda: "Element not found: #saved"
    assert g.set(15) == ("ok", {"stock": 15})
    assert g.stock() == 15 and len(g.shop.runs) == 1


@pytest.mark.parametrize("look", ["the same call", "another call", "tick", "resolve"])
def test_a_change_shown_late_is_confirmed_when_it_is_read_again(g, look):
    g.shop.late()
    assert "not confirmed" in g.set(15)[1]
    assert "not confirmed" in g.set(15)[1] and len(g.shop.runs) == 1    # still not shown, still held
    g.shop.shown = None
    if look == "the same call":
        assert g.set(15) == ("ok", {"stock": 15})
    elif look == "another call":
        assert g.set(20)[0] == "ok" and g.shop.runs[1] == ("set", "P-1", 20)
    elif look == "tick":
        Ticker(g.ex, 60).once()
    else:
        assert len(g.resolve()["happened"]) == 1
    assert g.open() == [] and g.stock() == (20 if look == "another call" else 15)
    assert len(g.shop.runs) == (2 if look == "another call" else 1)


def test_someone_elses_change_after_it_is_left_to_a_person(g):
    g.shop.does = lambda p, stock: p.update(stock=7)                    # ours landed, then someone sold down to 7
    assert "not confirmed" in g.set(15)[1]
    g.late_by = timedelta(days=1)
    assert "neither" in g.resolve()["still_unknown"][0]["why"]          # never "did not happen"
    [eid] = g.open()
    resolve_unknown_by_person(g.ex, eid, False, DANA)
    assert g.open() == []


def test_a_change_that_also_changed_something_else_is_left_to_a_person(g):
    g.shop.does = lambda p, stock: p.update(stock=stock, title="")
    assert "not confirmed" in g.set(15)[1]
    assert "title changed too" in g.resolve()["still_unknown"][0]["why"] and g.stock() == 10


def test_a_run_that_lands_after_the_wait_stays_held(g):
    g.lose("set_stock", acts=False)                                     # the proxy stopped waiting; it still runs
    assert g.set(15)[0] == "error"
    g.back()
    g.late_by = timedelta(days=1)
    assert "may still be running" in g.resolve()["still_unknown"][0]["why"]
    assert "may have happened" in g.set(15, "again")[1] and g.shop.runs == []
    g.shop.products["P-1"]["stock"] = 15                                # it lands
    assert len(g.resolve()["happened"]) == 1 and g.stock() == 15


# -- what the executor may say -----------------------------------------------------------------------
def test_an_executor_that_never_submitted_settles_at_once(g):
    g.shop.does = lambda p, stock: None
    g.shop.says = lambda: {"submitted": False, "reason": "a sign-in page"}
    status, text = g.set(15)
    assert status == "error" and "a sign-in page" in text
    assert g.open() == [] and g.stock() == 10


@pytest.mark.parametrize("says", ['{"submitted": false}', {"submitted": "false"}, {"submitted": None}, {"submitted": True}])
def test_only_a_structured_false_means_it_never_submitted(g, says):
    g.shop.does = lambda p, stock: None
    g.shop.says = lambda: says
    assert "not confirmed" in g.set(15)[1] and len(g.open()) == 1


def test_an_api_that_answers_submitted_false_is_still_believed_as_before(tmp_path):
    t = {k: {**v, **({"read_back": {"tool": "get_product", "done": v["read_back"]["done"]}} if "read_back" in v else {})}
         for k, v in bound().items()}
    g = Gate(tmp_path, shop=Console(), d=console_domain(), tools_=t)
    g.shop.says = lambda: {"submitted": False}
    assert g.problems == [] and g.call("set_stock", product="P-1", stock=15)[0] == "ok"
    assert g.shop.reads == 1                                            # nor is anything read back


# -- before the call ----------------------------------------------------------------------------------
@pytest.mark.parametrize("edit, why", [
    (lambda p: p.pop("title"), "does not show title"),
    (lambda p: p.pop("note", None), "cannot be decided"),
])
def test_a_call_a_read_back_could_not_judge_is_not_sent(tmp_path, edit, why):
    g = Screen(tmp_path, bound(done="answer.stock == params.stock and answer.note == 'x'")
               if "cannot" in why else None)
    edit(g.shop.products["P-1"])
    if "cannot" in why:
        g.shop.products["P-1"]["stock"] = 15                            # so that `note` decides
    status, text = g.set(15)
    assert status == "error" and why in text and "nothing was sent" in text
    assert g.shop.runs == [] and g.open() == []


def test_done_can_compare_with_what_was_there_before(tmp_path):
    g = Screen(tmp_path, bound(done="answer.last != before.last and answer.last_qty == params.stock"))
    p = g.shop.products["P-1"]
    p.update(last="A-1", last_qty=5)
    g.shop.does = lambda p, stock: p.update(last="A-2", last_qty=stock, stock=p["stock"] + stock)
    assert g.set(5) == ("ok", {"stock": 15})                            # the same quantity as last time, a new record


def test_an_actions_second_call_is_read_anew(tmp_path):
    def twice(raw):
        raw["actions"]["set_stock"]["effects"].append(
            {"call": "mcp:retire", "with": {"product": "target.id"}, "reply": "stocked"})
    t = bound()
    t["retire"].update(action="set_stock", read_back={**t["retire"]["read_back"], "unchanged": ["stock"]})
    g = Screen(tmp_path, t, twice)
    g.shop.does = lambda p, stock: p.update(stock=stock) if stock else p.update(stage="retired")
    g.set(15)
    assert g.open() == [] and len(g.shop.runs) == 2                     # `unchanged` is 15 now, not 10
    sent = g.ex.store.read(next(s for s in g.ex.store.streams() if s.startswith("effect:mcp:retire")))[0]
    assert sent.payload["before"] == {"stage": "live", "stock": 15}


def test_a_timers_call_is_settled_the_same_way(tmp_path):
    g = Screen(tmp_path, edit=with_timer)
    g.shop.late()
    Ticker(g.ex, 60).once()
    assert g.shop.runs == [("set", "P-1", 15)] and len(g.open()) == 1 and g.stock() == 10
    Ticker(g.ex, 60).once()
    assert len(g.shop.runs) == 1
    g.shop.shown = None
    Ticker(g.ex, 60).once()
    assert g.open() == [] and g.stock() == 15 and len(g.shop.runs) == 1


def test_a_refused_reply_is_not_retried_at_every_look(tmp_path):
    def low_only(raw):
        raw["actions"]["stocked"]["preconditions"] += [{"id": "low", "check": "target.stock < 5", "reason": "Not low."}]
    g = Screen(tmp_path, edit=low_only)
    g.set(15)
    [eid] = g.open()
    n = len(g.events(eid))
    Ticker(g.ex, 60).once()
    g.set(16)
    assert len(g.events(eid)) == n and len(g.shop.runs) == 1


# -- what does not start ------------------------------------------------------------------------------
def problems(tmp_path, tools=None, edit=None, d=None, terms="checked", **upstream):
    f = write(tmp_path / "b.yaml", tools, **upstream)
    confirm_binding(f, DANA, terms=terms)
    b, d = Binding.load(f), d or console_domain(edit)
    return " | ".join(register(b, Upstream(Console().m).tools(), d) + check(d, b))


def test_a_screen_needs_a_read_before_and_after(tmp_path):
    t = bound()
    del t["set_stock"]["load"], t["set_stock"]["read_back"]
    assert "has no `load` or `read_back`" in problems(tmp_path, t)


def test_an_action_may_not_record_what_no_one_has_read_back(tmp_path):
    def sets(raw):
        raw["actions"]["set_stock"]["effects"].insert(0, {"set": {"target.stock": "params.stock"}})
    assert "set_stock sets a fact itself" in problems(tmp_path, edit=sets)

    def moves(raw):
        raw["transitions"]["Product"]["matrix"]["live"]["retire"] = "retired"
    assert "moves live to retired before anything is read back" in problems(tmp_path, edit=moves)


def test_a_screen_may_not_create(tmp_path):
    t = {"set_stock": {"action": "create", "new_id": "product",
                       "read_back": {"tool": "get_product", "done": "answer.stock == params.stock"}},
         "get_product": {"read": True}}
    assert "creates an object through a screen" in problems(tmp_path, t, d=domain())


@pytest.mark.parametrize("done, why", [("before.stock == params.stock", "reads nothing from `answer`"),
                                       ("answer.stock == target.stock", "reads target")])
def test_done_must_look_at_the_answer(tmp_path, done, why):
    assert why in problems(tmp_path, bound(done=done))


def test_screen_words_need_a_screen(tmp_path):
    out = problems(tmp_path, bound(done="answer.stock != before.stock"), screen=False)
    assert "read_back has unchanged, which only a screen uses" in out and "`before` is for `screen: true`" in out


@pytest.mark.parametrize("bad, why", [({"settle_after": "soon"}, "is not a time"), ({"settle_after": 2}, "is not a time"),
                                      ({"unchanged": "title"}, "is a list of fields")])
def test_a_badly_written_read_back_is_refused(tmp_path, bad, why):
    assert Binding.load(write(tmp_path / "b.yaml")).tools["set_stock"].read_back["settle_after"] == "2m"
    with pytest.raises(SystemExit, match=why):
        Binding.load(write(tmp_path / "b.yaml", bound(**bad)))


# -- a person confirms that the system allows it --------------------------------------------------------
def test_a_screen_does_not_start_without_the_terms_record(tmp_path):
    f = write(tmp_path / "b.yaml")
    for nothing in (None, "  "):
        with pytest.raises(SystemExit, match="terms"):
            confirm_binding(f, DANA, terms=nothing)
    confirm_binding(f, DANA, terms="https://console.example/terms §4")
    b = Binding.load(f)
    assert b.unconfirmed() is None and b.confirmed["terms"] == "https://console.example/terms §4"
    b.confirmed.pop("terms")
    assert "terms" in b.unconfirmed()


def test_making_a_confirmed_server_a_screen_asks_again(tmp_path):
    f = write(tmp_path / "b.yaml", screen=False)
    confirm_binding(f, DANA)                                            # an ordinary server needs none
    assert Binding.load(f).unconfirmed() is None
    f.write_text(f.read_text().replace("screen: false", "screen: true"))
    assert "changed after" in Binding.load(f).unconfirmed()


def test_confirm_binding_asks_for_the_terms(tmp_path, monkeypatch, capsys):
    from toprope.proxy import cli
    f, d = write(tmp_path / "b.yaml"), tmp_path / "d.yaml"
    d.write_text(yaml.safe_dump(console_domain().model_dump(mode="json", by_alias=True, exclude_none=True)))
    monkeypatch.setattr(Upstream, "open", classmethod(lambda cls, spec: cls(Console().m)))
    monkeypatch.setenv("TOPROPE_TOKEN", "t-dana")
    args = ["--confirm-binding", "--domain", str(d), "--binding", str(f), "--identity", f"static:{EX / 'tokens.yaml'}"]
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit, match="--terms"):
        cli.main(args)
    assert "confirmed" not in f.read_text()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "the vendor's mail of 3 May" if "terms" in prompt else "n")
    cli.main(args)
    assert Binding.load(f).confirmed["terms"] == "the vendor's mail of 3 May" and Binding.load(f).unconfirmed() is None


def test_a_page_that_is_not_the_object_never_means_it_did_not_happen(tmp_path):
    t = bound(done="exists(answer.receipt)")
    del t["set_stock"]["read_back"]["unchanged"]
    g = Screen(tmp_path, t)
    g.shop.does = lambda p, stock: p.update(receipt="R-1")
    g.shop.late()
    g.set(15)
    g.late_by = timedelta(days=1)
    g.shop.shown = {"P-1": {"error": "Please sign in"}}                 # no receipt here either, as before the call
    assert "does not show" in g.resolve()["still_unknown"][0]["why"] and len(g.open()) == 1
    g.shop.shown = None
    assert len(g.resolve()["happened"]) == 1


# -- the review of #386 -------------------------------------------------------------------------------
def test_every_action_that_calls_a_screen_is_checked(tmp_path):
    def sets(raw):                                                      # a timer's action, which no tool is bound to
        raw["actions"]["restock"]["effects"].append({"set": {"target.stock": 15}})
    assert "restock sets a fact itself" in problems(tmp_path, edit=sets)

    def moves(raw):
        raw["transitions"]["Product"]["matrix"]["live"]["restock"] = "retired"
    assert "restock moves live to retired" in problems(tmp_path, edit=moves)


@pytest.mark.parametrize("reply", ["stocked", "retired"])               # one sets a fact, one moves the stage
@pytest.mark.parametrize("checks", [[], ["params.ok == true or target.stage == 'live'"]])
def test_a_reply_must_look_at_whether_it_happened(tmp_path, reply, checks):
    def blind(raw):
        raw["actions"][reply]["preconditions"] = [{"id": "c", "check": c, "reason": "No."} for c in checks]
    assert f"the reply {reply} records the change even when" in problems(tmp_path, edit=blind)


def test_a_handoff_may_not_leave_before_the_read_back(tmp_path):
    def tells(raw):
        raw["handoffs"] = {"tell": {"when": {"action": "set_stock"}, "target": "target.id", "params": {},
                                    "to": {"domain": "ads", "interface": "1.x", "action": "note"}}}
    assert "handoff tell leaves when set_stock is taken" in problems(tmp_path, edit=tells)


def second_call(raw):
    raw["actions"]["set_stock"]["effects"].append(
        {"call": "mcp:retire", "with": {"product": "target.id"}, "reply": "stocked"})


def test_a_failed_read_before_a_call_only_delays_it(tmp_path):
    t = bound()
    t["retire"].update(action="set_stock")
    g = Screen(tmp_path, t, second_call)
    g.shop.does = lambda p, stock: p.update(stock=stock) if stock else p.update(stage="retired")
    g.shop.late()
    g.set(15)                                                           # the first is not shown yet: the second waits
    g.shop.shown, reads = None, []

    def second_read_fails(name, args):
        if name == "get_product":
            reads.append(name)
            if len(reads) == 2:
                raise TimeoutError("slow")
        return g.real(name, args)
    g.up.call = second_read_fails
    assert len(g.resolve()["happened"]) == 1 and [r[0] for r in g.shop.runs] == ["set"]
    assert len(g.resolve()["sent"]) == 1 and [r[0] for r in g.shop.runs] == ["set", "retire"]


def test_another_objects_page_settles_nothing(g):
    g.shop.does = lambda p, stock: g.shop.__setattr__("shown", {"P-1": {"id": "P-2", "stage": "live", "stock": 15, "title": "Tent"}})
    assert "not confirmed" in g.set(15)[1] and g.stock() == 10
    assert "answered about 'P-2'" in g.resolve()["still_unknown"][0]["why"]


def test_a_slow_read_is_as_old_as_when_it_was_asked_for(g):
    g.shop.late()
    g.set(15)
    g.late_by = timedelta(seconds=10)

    def slow(name, args):
        g.late_by = timedelta(minutes=10)                               # the old page comes back long after
        return g.real(name, args)
    g.up.call = slow
    assert g.resolve()["did_not_happen"] == [] and len(g.open()) == 1


def test_the_agent_is_not_shown_values_or_told_what_was_not_read(tmp_path):
    g = Screen(tmp_path, bound(done="answer.secret == params.stock"))
    g.shop.products["P-1"]["secret"] = "top-secret"
    assert "cannot be decided" in (text := g.set(15)[1]) and "top-secret" not in text
    g = Screen(tmp_path)
    g.shop.does = lambda p, stock: p.update(stock=stock, title="Gone")  # it does show the change
    g.shop.says = lambda: "secret page text"
    text = g.set(15)[1]
    assert "does not show" not in text and "secret" not in text


def test_a_persons_yes_does_not_blank_a_fact(g):
    g.shop.does = lambda p, stock: p.update(stock=7)
    g.set(15)
    [eid] = g.open()
    resolve_unknown_by_person(g.ex, eid, True, DANA)
    assert g.stock() == 10 and g.open() == []                           # as the gate had it, until it is read again


def test_a_refused_command_leaves_no_reading_behind(tmp_path):
    def small(raw):
        raw["actions"]["set_stock"]["preconditions"] = [{"id": "m", "check": "params.stock < 100", "reason": "Too many."}]
    g = Screen(tmp_path, edit=small)
    assert "Too many" in g.set(500)[1] and g.ex.readings == {}


def test_two_calls_may_share_the_reply_that_moves_the_stage(tmp_path):
    def shared(raw):
        raw["actions"]["retire"]["effects"].insert(
            0, {"call": "mcp:set_stock", "with": {"product": "target.id", "stock": "0"}, "reply": "stocked"})
        raw["transitions"]["Product"]["matrix"]["retiring"]["stocked"] = "retiring"
    t = bound()
    t["set_stock"]["action"] = "retire"                                 # its own reply leaves the stage; `retired` moves it
    assert "moves live to retiring" not in problems(tmp_path, t, edit=shared)


def test_what_a_confirmed_change_sets_off_is_sent_too(tmp_path):
    def follows(raw):
        raw["links"] = {"twin": {"from": "Product", "to": "Product", "cardinality": "many-to-one"}}
        raw["world"]["fixtures"] = [{"Product": {"id": "P-2", "stage": "live", "stock": 1}},
                                    {"Product": {"id": "P-1", "stage": "live", "stock": 10, "twin": "P-2"}}]
        raw["reactions"] = {"both": {"on": "Product", "when": "new.stock == 12", "do": "restock", "to": "twin"}}
    g = Screen(tmp_path, edit=follows)
    assert g.problems == []
    g.shop.products["P-2"] = {"stage": "live", "stock": 1, "title": "Peg"}
    g.set(12)
    assert g.shop.runs == [("set", "P-1", 12), ("set", "P-2", 15)] and g.ex.state("P-2")["stock"] == 15


def cycle(raw):
    raw["links"] = {"twin": {"from": "Product", "to": "Product", "cardinality": "many-to-one"}}
    raw["world"]["fixtures"] = [{"Product": {"id": "P-2", "stage": "live", "stock": 1, "twin": "P-1"}},
                                {"Product": {"id": "P-1", "stage": "live", "stock": 10, "twin": "P-2"}}]
    raw["actions"]["restock"]["effects"][0]["with"]["stock"] = "target.stock + 100"
    raw["reactions"] = {"both": {"on": "Product", "when": "new.stock > old.stock", "do": "restock", "to": "twin"}}


def test_reactions_that_go_through_calls_stop_at_the_depth_limit(tmp_path):
    g = Screen(tmp_path, edit=cycle)
    g.shop.products["P-2"] = {"stage": "live", "stock": 1, "title": "Peg"}
    assert g.problems == []
    g.set(12)
    assert len(g.shop.runs) == 1 + g.ex.REACTION_DEPTH
    assert "ReactionDepthReached" in [e.type for s in ("P-1", "P-2") for e in g.ex.attempts(s)]


def unread_before(g):
    """`get_product` fails from the second read on: the call was allowed, and is read once more to be sent."""
    g.shop.broken = True

    def call(name, args):
        if name == "look" and g.shop.broken:
            raise TimeoutError("slow")
        return g.real("get_product" if name == "look" else name, args)
    g.up.call = call


@pytest.fixture
def two_reads(tmp_path):
    t = bound(tool="look")
    t["look"] = {"read": True}
    con = Console()

    @con.m.tool(annotations={"readOnlyHint": True})
    def look(product: str) -> dict:
        return {}
    g = Screen(tmp_path, t, with_close, shop=con)
    unread_before(g)
    return g


def with_close(raw):
    raw["actions"]["close"] = {"description": "Close.", "actor": ["support"], "target": "Product", "effects": []}
    raw["transitions"]["Product"]["matrix"]["live"]["close"] = "retired"


def test_a_call_that_waits_is_shown_and_can_be_dropped(two_reads):
    g = two_reads
    [eid] = [w.split("(")[1].split(")")[0] for w in [g.set(15)[1]]]
    assert eid.startswith("mcp:set_stock:P-1@")
    [w] = g.resolve()["waiting"]
    assert w["effect"] == eid and f"--resolve-unknown {eid} --happened no" in w["why"]
    resolve_unknown_by_person(g.ex, eid, False, DANA)
    assert g.resolve()["waiting"] == [] and g.shop.runs == []


def test_a_call_is_not_sent_once_the_object_moved_on(two_reads):
    g = two_reads
    g.set(15)
    assert g.ex.submit("t-dana", "close", "P-1", {}, "k").status == "ok"
    g.shop.broken = False
    report = g.resolve()
    assert g.shop.runs == [] and report["waiting"] == [] and report["sent"][0]["result"] == "EffectFailed"


def test_a_page_may_have_an_id_of_its_own(tmp_path):
    g = Screen(tmp_path)
    g.b.sync["Product"] = {"list": "list_products", "id": "sku"}
    g.shop.products["P-1"].update(id=4711, sku="P-1")
    assert g.set(15) == ("ok", {"stock": 15})


def test_a_reply_may_record_its_own_change_and_call_next(tmp_path):
    def chain(raw):
        raw["actions"]["stocked"]["effects"].append(
            {"call": "mcp:retire", "with": {"product": "target.id"}, "reply": "retired"})
    assert "stocked" not in problems(tmp_path, edit=chain)


def test_a_screen_takes_the_time_it_needs_to_be_read(g, monkeypatch):
    waits, real = [], Upstream.call
    monkeypatch.setattr(Upstream, "call", lambda self, *a: waits.append(self.wait) or real(self, *a))
    g.shop.does = lambda p, stock: None
    g.set(15)
    g.set(15)                                                            # looks again
    assert len(waits) == 4 and set(waits) == {120}


def test_a_screen_is_not_read_right_after_a_lost_answer(g):
    """Its run may still be going: only asking again, a tick or `--resolve` looks."""
    g.lose("set_stock", acts=False, reads=True)
    assert g.set(15)[0] == "error" and len(g.open()) == 1
    assert g.shop.reads == 1                                             # the one before the call
