"""A screen's run that outlasts the proxy's wait: the executor says whether it ended (ADR-0074 §3, stage 2)."""
import asyncio
from datetime import timedelta

import pytest
import yaml
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from test_proxy_calls import _no_leftover_tools  # noqa: F401
from test_proxy_screen import DANA, Console, Screen, bound, console_domain, write
from toprope import kernel
from toprope.proxy import Binding, Ticker, Upstream, check, confirm_binding, register


class Runs(Console):
    """An executor that knows its runs by the id the proxy gives them."""

    def __init__(self, takes_run=True, status=True):
        super().__init__()
        self.ids, self.state, self.slow = [], {}, 0
        self.m = MCPServer(name="console")

        async def run(tool, product, stock, run_id):
            self.ids.append(run_id)
            self.runs.append((tool, product, stock))
            self.state[run_id] = {"status": "running"}
            await asyncio.sleep(self.slow)
            self.does(self.products[product], stock)
            self.state[run_id] = {"status": "ended"}
            return self.says()

        if takes_run:
            @self.m.tool()
            async def set_stock(product: str, stock: int, run: str) -> dict:
                return await start("set", product, stock, run)

            @self.m.tool()
            async def retire(product: str, run: str) -> dict:
                return await start("retire", product, None, run)
        else:
            @self.m.tool()
            async def set_stock(product: str, stock: int) -> dict:
                return {}

            @self.m.tool()
            async def retire(product: str) -> dict:
                return {}
        start = run

        @self.m.tool(annotations={"readOnlyHint": True})
        def get_product(product: str) -> dict:
            self.reads += 1
            return {"id": product, **(self.shown or self.products)[product]}

        @self.m.tool(annotations={"readOnlyHint": True})
        def list_products() -> dict:
            return {"items": []}

        if status:
            @self.m.tool(annotations={"readOnlyHint": True})
            def run_status(run: str) -> dict:
                return self.state.get(run, {"status": "unknown"})


class Running(Screen):
    def __init__(self, tmp_path, **kw):
        super().__init__(tmp_path, shop=Runs(), **kw)

    def _load(self, f, tools):
        confirm_binding(write(f, tools, run_status="run_status"), DANA, terms="checked")
        return Binding.load(f)

    def lost(self, stock=15, acts=False, key="k", **state):
        """A run whose answer never came."""
        self.lose("set_stock", acts=acts)
        out = self.set(stock, key)
        self.back()
        [eid] = self.open()
        self.shop.state[self.run_of(eid)] = state
        return eid, out

    def run_of(self, eid):
        return self.ex.store.read(f"effect:{eid}")[0].payload["run"]


@pytest.fixture
def r(tmp_path):
    g = Running(tmp_path)
    assert g.problems == []
    return g


def test_each_run_gets_an_id_of_its_own_and_the_agent_does_not_see_it(r):
    from mcp import Client

    async def schema():
        async with Client(r.server) as c:
            return next(t for t in (await c.list_tools()).tools if t.name == "set_stock").input_schema
    s = asyncio.run(schema())
    assert "run" not in s["properties"] and "run" not in s.get("required", [])
    assert r.set(15) == ("ok", {"stock": 15})
    assert r.set(20)[0] == "ok"
    one, two = r.shop.ids
    assert one != two and [r.run_of(i.split("#")[0]) for i in (one, two)] == [one, two]     # it names the effect


def test_two_stores_in_front_of_one_executor_do_not_share_an_id(tmp_path):
    ids = []
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        g = Running(tmp_path / name)
        assert g.set(15)[0] == "ok"
        ids += g.shop.ids
        kernel.UPSTREAM_SERVICES.clear()
    assert ids[0].split("#")[0] == ids[1].split("#")[0] and ids[0] != ids[1]


def test_an_error_does_not_say_that_the_run_ended(r):
    real = r.up.call

    def call(name, args):
        if name == "set_stock":
            r.shop.runs.append(("set", args["product"], args["stock"]))
            r.shop.state[args["run"]] = {"status": "running"}
            return CallToolResult(content=[TextContent(type="text", text="page timeout")], is_error=True)
        return real(name, args)
    r.up.call = call
    assert "may still be going" in r.set(15, "k")[1]
    r.late_by = timedelta(days=1)
    assert "still going" in r.resolve()["still_unknown"][0]["why"]
    r.shop.state[r.run_of(r.open()[0])] = {"status": "ended"}
    r.resolve()
    r.late_by = timedelta(days=2)
    assert len(r.resolve()["did_not_happen"]) == 1 and len(r.shop.runs) == 1


def test_a_run_still_going_is_held_even_if_the_page_shows_the_change(r):
    eid, _ = r.lost(acts=True, status="running")
    assert "still going" in r.resolve()["still_unknown"][0]["why"] and "may still be going" in r.set(15, "k")[1]
    r.shop.state[r.run_of(eid)] = {"status": "ended"}
    assert len(r.resolve()["happened"]) == 1 and r.stock() == 15


def test_a_run_whose_id_was_never_kept_is_for_a_person(r):
    """One sent before the binding named `run_status`."""
    tool = r.b.upstream.pop("run_status")
    r.lose("set_stock", acts=False)
    r.set(15, "k")
    r.back()
    r.b.upstream["run_status"] = tool
    asked, real = [], r.up.call
    r.up.call = lambda name, args: (asked.append(name), real(name, args))[1]
    r.late_by = timedelta(days=1)
    assert "a person decides" in r.resolve()["still_unknown"][0]["why"] and "run_status" not in asked


def test_a_run_that_outlasts_the_wait_is_settled_when_it_ends(r):
    r.shop.slow, r.up.wait = 1.0, 0.3
    text = r.set(15, "k")[1]
    assert "may still be going" in text and "same key" in text
    r.up.wait = 5
    assert "still going" in r.resolve()["still_unknown"][0]["why"]
    asyncio.run(asyncio.sleep(1))
    assert r.set(15, "k") == ("ok", {"stock": 15})                      # the same key: read back, not sent again
    assert len(r.shop.runs) == 1 and r.stock() == 15 and r.open() == []


def test_a_run_that_ended_and_changed_nothing_did_not_happen(r):
    eid, _ = r.lost(status="ended")
    assert "may take 2m" in r.resolve()["still_unknown"][0]["why"]      # `settle_after` counts from when it was known
    r.late_by = timedelta(minutes=3)
    real, asked = r.up.call, []
    r.up.call = lambda name, args: (asked.append(name), real(name, args))[1]
    [no] = r.resolve()["did_not_happen"]
    r.back()
    assert "run_status" not in asked                                    # known to have ended: not asked twice
    assert no["effect"] == eid and r.open() == [] and r.stock() == 10
    r.shop.does = lambda p, stock: p.update(stock=stock)
    assert r.set(15, "k2")[0] == "ok"


def test_an_earlier_time_does_not_count_for_settle_after(r):
    r.lost(status="running", submitted=False)                           # not yet: only an ended run can say so
    r.late_by = timedelta(hours=1)
    assert "still going" in r.resolve()["still_unknown"][0]["why"]
    r.shop.state[r.run_of(r.open()[0])] = {"status": "ended"}
    assert r.resolve()["did_not_happen"] == []                          # it ended an hour after it was sent, or later
    assert len(r.open()) == 1


@pytest.mark.parametrize("state", [{"status": "unknown"}, {"status": "done"}, {}, {"submitted": False}])
def test_a_run_the_executor_cannot_speak_for_is_for_a_person(r, state):
    r.lost(**state)
    r.late_by = timedelta(days=1)
    assert "a person decides" in r.resolve()["still_unknown"][0]["why"] and len(r.open()) == 1


def no_answer():
    raise TimeoutError("slow")


@pytest.mark.parametrize("silent", [no_answer, lambda: CallToolResult(content=[], structured_content={"status": "ended"}, is_error=True)])
def test_a_status_that_is_not_answered_settles_nothing(r, silent):
    """The executor may be busy with that very run."""
    r.lost(acts=True, status="ended")
    real = r.up.call
    r.up.call = lambda name, args: silent() if name == "run_status" else real(name, args)
    assert "did not answer" in r.resolve()["still_unknown"][0]["why"] and len(r.open()) == 1
    r.back()
    assert len(r.resolve()["happened"]) == 1 and r.stock() == 15        # asked again


def test_a_run_nobody_can_speak_for_can_still_be_seen_to_have_happened(r):
    r.lost(acts=True, status="unknown")
    assert len(r.resolve()["happened"]) == 1 and r.stock() == 15


def test_a_lost_answer_that_nothing_was_submitted_is_found(r):
    eid, _ = r.lost(status="ended", submitted=False, reason="a sign-in page")
    [no] = r.resolve()["did_not_happen"]
    assert no["effect"] == eid and r.open() == []
    assert "a sign-in page" in r.set(15, "k")[1]


def test_the_status_is_asked_before_the_page_is_read(r):
    """A run that ends between the two would otherwise be judged by a page from before it ended."""
    r.lost(status="ended")
    asked = []
    real = r.up.call
    r.up.call = lambda name, args: (asked.append(name), real(name, args))[1]
    r.resolve()
    assert asked == ["run_status", "get_product"]


def test_a_tick_settles_it(r):
    r.lost(status="ended")
    Ticker(r.ex, 60).once()
    r.late_by = timedelta(minutes=3)
    Ticker(r.ex, 60).once()
    assert r.open() == []


def problems(tmp_path, con, tools=None, edit=None, **upstream):
    f = write(tmp_path / "b.yaml", tools, **{"run_status": "run_status", **upstream})
    confirm_binding(f, DANA, terms="checked")
    b, d = Binding.load(f), console_domain(edit)
    return " | ".join(register(b, Upstream(con.m).tools(), d) + check(d, b))


def test_what_run_status_needs(tmp_path):
    assert problems(tmp_path, Runs()) == ""
    assert "which is not a read-only tool" in problems(tmp_path, Runs(status=False))
    assert "which is not a read-only tool" in problems(tmp_path, Runs(), run_status="set_stock")
    assert "set_stock takes no `run`" in problems(tmp_path, Runs(takes_run=False))
    t = bound()
    t["set_stock"]["params"] = {"stock": "run"}
    assert "takes its `run` from the declaration" in problems(tmp_path, Runs(), t)

    def named_run(raw):
        raw["actions"]["set_stock"]["params"]["run"] = {"type": "string"}
    assert "takes its `run` from the declaration" in problems(tmp_path, Runs(), edit=named_run)


@pytest.mark.parametrize("up", [{"run_status": 3}, {"run_status": ""}, {"run_status": "run_status", "screen": False}])
def test_run_status_is_for_a_screen(tmp_path, up):
    f = tmp_path / "b.yaml"
    f.write_text(yaml.safe_dump({"upstream": {"command": ["x"], "screen": True, **up}, "tools": bound()}))
    with pytest.raises(SystemExit, match="names a tool"):
        Binding.load(f)
