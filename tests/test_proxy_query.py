"""One question over a server's whole list, answered at the gate; `--sync` reads every page (ADR-0076)."""
import asyncio
import json
import random
from types import SimpleNamespace

import pytest
import yaml
from mcp import Client

from toprope import proxy
from toprope.proxy import Binding, build_proxy, check, lists, sync

from test_proxy_calls import Gate, Shop, _no_leftover_tools, domain, tools  # noqa: F401  (a fixture)

PAGED = {"list": "list_products", "id": "id", "items": "products", "page": "page", "pages": "pages", "query": True}
NAMES = ["Blue Mug", "blue cup", "Red Mug", "Tin"]


def facts(raw):
    raw["objects"]["Product"]["properties"] |= {
        "name": {"type": "string", "optional": True}, "price": {"type": "number", "optional": True},
        "made": {"type": "datetime", "optional": True}, "sale": {"type": "boolean", "optional": True}}


def rows_(n, seed=0):
    r = random.Random(seed)
    return {f"P-{i}": {"stage": r.choice(["live", "retiring", "retired"]), "stock": r.randrange(20),
                       "name": r.choice([*NAMES, None]), "price": r.choice([None, 0.1, 0.2, 3, 12.5]),
                       "made": r.choice([None, "2026-01-02", "2026-01-02T09:00:00+09:00", "2026-03-01T00:00:00Z"]),
                       "sale": r.choice([True, False, None])} for i in range(1, n + 1)}


class Paged(Shop):
    """The shop, whose list comes in pages of `size`."""

    def __init__(self, products, size=3):
        super().__init__()
        self.products, self.size, self.asked, self.after = products, size, [], {}
        self.m._tool_manager._tools.pop("list_products")

        @self.m.tool(annotations={"readOnlyHint": True})
        def list_products(page: int = 1) -> dict:
            self.asked.append(page)
            rows = [{"id": i, **p} for i, p in self.products.items()]
            out = {"products": rows[(page - 1) * size:page * size], "page": page, "pages": -(-len(rows) // size)}
            if page in self.after:
                self.after.pop(page)()
            return out


def gate(tmp_path, products=None, size=3, spec=None, edit=facts, bound=None):
    shop = Paged(rows_(10) if products is None else products, size)
    g = Gate(tmp_path, shop, domain(edit), bound or tools())
    f = tmp_path / "b.yaml"
    raw = yaml.safe_load(f.read_text())
    raw["sync"] = {"Product": spec or PAGED}
    f.write_text(yaml.safe_dump(raw))
    g.b = Binding.load(f)
    g.problems = lists.tool_problems(g.b.sync, g.b.tools, g.up.tools()) + check(g.d, g.b, confirmation=False)
    g.server = build_proxy(g.ex, g.b, g.up, lambda: "t-dana")
    return g


def ask(g, **question):
    status, got = g.call("list_products_query", **question)
    assert status == "ok", got
    return got


# -- the answers ------------------------------------------------------------------------------------------
def test_a_question_reads_every_page_and_answers_only_what_was_asked(tmp_path):
    g = gate(tmp_path, {f"P-{i}": {"stage": "live" if i < 6 else "retired", "stock": i} for i in range(1, 9)})
    assert g.problems == []
    assert ask(g, where={"stage": "live"}, total=["stock"]) == {"count": 5, "total": {"stock": 15}} and g.shop.asked == [1, 2, 3]
    assert ask(g, where={"stock": {"at_least": 7}}, show=["stage"]) == {
        "count": 2, "rows": [{"id": "P-7", "stage": "retired"}, {"id": "P-8", "stage": "retired"}]}
    assert ask(g, total=[]) == {"count": 8}
    assert ask(g, where={"id": {"in": ["P-1", "P-8"]}})["rows"] == [
        {"id": "P-1", "stage": "live", "stock": 1}, {"id": "P-8", "stage": "retired", "stock": 8}]
    g.shop.products["P-1"]["stock"] = 100                                             # as the server has it now
    assert ask(g, where={"id": "P-1"}, total=["stock"])["total"] == {"stock": 100}


def plain(rows, where):
    """The same question, by hand: a second opinion on what it means."""
    from datetime import UTC, datetime

    def when(v):
        at = datetime.fromisoformat(v)
        return at if at.tzinfo else at.replace(tzinfo=UTC)

    def ok(p, have, want):
        c = (lambda x: when(x) if x is not None else None) if p == "made" else (lambda x: x)
        if not isinstance(want, dict):
            return c(have) == c(want)
        return all({"not": lambda v: c(have) != c(v), "in": lambda v: any(c(have) == c(x) for x in v),
                    "contains": lambda v: have is not None and v.lower() in have.lower(),
                    "at_least": lambda v: have is not None and not c(have) < c(v),
                    "at_most": lambda v: have is not None and not c(have) > c(v)}[t](v) for t, v in want.items())
    return [i for i, r in rows.items() if all(ok(p, {"id": i, **r}[p], w) for p, w in where.items())]


def test_random_questions_are_answered_as_a_plain_script_does():
    values = {"stage": ["live", "retiring", "retired"], "stock": [0, 5, 10], "name": [*NAMES, None], "price": [0.1, 3, None],
              "made": ["2026-01-02T00:00:00Z", "2026-01-31", None], "sale": [True, False, None]}
    d, r = domain(facts), random.Random(7)

    def condition(p):
        v = [x for x in values[p] if x is not None]
        tests = [("not", r.choice(values[p])), ("in", r.sample(values[p], 2))]
        tests += [("contains", r.choice(["mug", "BLUE", "x"]))] if p == "name" else []
        tests += [(t, r.choice(v)) for t in ("at_least", "at_most")] if p in ("stock", "price", "made") else []
        return r.choice(values[p]) if r.random() < 0.4 else dict(r.sample(tests, r.randint(1, 2)))
    some = 0
    for n in range(400):
        rows, size = rows_(r.randrange(0, 25), n), r.randint(1, 9)

        def call(name, args, rows=rows, size=size):
            all_, k = [{"id": i, **x} for i, x in rows.items()], args["page"]
            return SimpleNamespace(is_error=False, structured_content={"products": all_[(k - 1) * size:k * size], "pages": -(-len(all_) // size)})
        up = SimpleNamespace(call=call)
        up.within = lambda s, up=up: up
        where = {p: condition(p) for p in r.sample(sorted(values), r.randint(0, 3))}
        want = plain(rows, where)
        got = lists.ask(d, "Product", PAGED, up, {"where": where, "show": [], "total": ["stock", "price"]}, lambda p: True)
        assert [x["id"] for x in got["rows"]] == want and got["count"] == len(want), where
        assert got["total"]["stock"] == sum(rows[i]["stock"] for i in want)
        prices = [rows[i]["price"] for i in want]
        assert got["total"]["price"] == pytest.approx(sum(p for p in prices if p is not None))
        assert got.get("without", {}).get("price", 0) == prices.count(None)
        some += bool(want)
    assert some > 100


def test_a_sum_of_tenths_is_exact_and_says_what_had_no_value(tmp_path):
    g = gate(tmp_path, {f"P-{i}": {"stage": "live", "stock": 1, "price": p} for i, p in enumerate([0.1, 0.2, None], 1)})
    assert ask(g, total=["price"]) == {"count": 3, "total": {"price": 0.3}, "without": {"price": 1}}


def test_at_most_a_hundred_rows_are_shown_and_all_are_counted(tmp_path):
    g = gate(tmp_path, {f"P-{i}": {"stage": "live", "stock": 1} for i in range(1, 131)}, size=50)
    got = ask(g, show=[], total=["stock"])
    assert (len(got["rows"]), got["more"], got["count"], got["total"]) == (100, 30, 130, {"stock": 130})


# -- never a part -------------------------------------------------------------------------------------------
def refused(g, says, **question):
    status, text = g.call("list_products_query", **question)
    assert status == "error" and says in text and "Fix:" in text, text
    return text


def test_a_page_that_fails_gives_no_answer(tmp_path):
    g = gate(tmp_path)

    def call(name, args):
        if args.get("page") == 3:
            raise TimeoutError("no answer")
        return g.real(name, args)
    g.up.call = call
    assert "count" not in refused(g, "page 3 got no answer", total=["stock"])
    g.up.call = lambda name, args: g.real("get_product", {"product": "P-404"})
    refused(g, "no such product", total=[])


def test_a_server_that_does_not_say_how_many_pages_gives_no_answer(tmp_path):
    refused(gate(tmp_path, spec={**PAGED, "pages": "of"}), "did not say how many pages there are (`of`)", total=[])


def test_a_list_too_long_to_read_gives_no_answer(tmp_path, monkeypatch):
    g = gate(tmp_path, {f"P-{i}": {"stage": "live", "stock": 1} for i in range(101)}, size=1)
    refused(g, "has 101 pages, over the 100", total=[])
    assert g.shop.asked == [1]
    now = [0.0]
    monkeypatch.setattr(lists.time, "monotonic", lambda: now[0])
    g = gate(tmp_path)
    g.up.call = lambda *a: (now.__setitem__(0, now[0] + 25), g.real(*a))[1]
    refused(g, "took over 60 seconds (3 of 4 read)", total=[])


def test_a_list_that_moves_once_is_read_again_and_one_that_keeps_moving_gives_no_answer(tmp_path):
    g = gate(tmp_path, {f"P-{i}": {"stage": "live", "stock": 1} for i in range(1, 9)})

    def to_the_front():
        rows = dict(g.shop.products)
        last = list(rows)[-1]
        g.shop.products = {last: rows.pop(last), **rows}
    g.shop.after[1] = to_the_front                                                    # P-3 comes again, P-8 not at all
    assert ask(g, total=["stock"]) == {"count": 8, "total": {"stock": 8}} and g.shop.asked == [1, 2, 3] * 2

    def call(name, args):
        out = g.real(name, args)
        to_the_front()
        return out
    g.up.call = call
    refused(g, "came on two pages, so another row may have been missed", total=["stock"])


def changing(r, rows, size, often, remove, seen):
    """A server whose list has rows moved, and removed too if `remove`, between any two pages. `seen` gets every state."""
    def call(name, args):
        k = args["page"]
        out = {"products": [{"id": i, "stage": "live", "stock": x} for i, x in rows[(k - 1) * size:k * size]], "pages": -(-len(rows) // size)}
        out |= {"total": len(rows)} if remove else {}
        if r.random() < often and rows:
            x = rows.pop(r.randrange(len(rows)))
            if not (remove and r.random() < 0.5):
                rows.insert(r.randrange(len(rows) + 1), x)
            seen.append({"count": len(rows), "total": {"stock": sum(x for _, x in rows)}})
        return SimpleNamespace(is_error=False, structured_content=out)
    up = SimpleNamespace(call=call)
    up.within = lambda s: up
    return up


@pytest.mark.parametrize("remove", [False, True])
def test_when_rows_move_or_go_the_answer_was_true_at_some_moment_or_is_refused(remove):
    d, r, right, no = domain(facts), random.Random(3), 0, 0
    for n in range(300):
        rows = [(f"P-{i}", 2 ** i) for i in range(r.randint(2, 14))]
        seen = [{"count": len(rows), "total": {"stock": sum(x for _, x in rows)}}]
        up = changing(r, rows, r.randint(1, 5), r.choice([0.1, 0.5, 1]), remove, seen)
        try:
            got = lists.ask(d, "Product", PAGED, up, {"total": ["stock"]}, lambda p: True)
        except lists.ListError:
            no += 1
            continue
        got.pop("changed_while_read", None)
        assert got in seen
        right += 1
    assert right > 50 and no > 50


def test_the_one_change_that_cannot_be_seen(tmp_path):
    """ADR-0076 §3 says so: a row goes from a page already read, and nothing the server gives changes."""
    g = gate(tmp_path, {f"P-{i}": {"stage": "live", "stock": 1} for i in range(1, 9)})
    g.shop.after[1] = lambda: g.shop.products.pop("P-1")
    got = ask(g, show=[])
    assert got["count"] == 7 and "P-4" not in [x["id"] for x in got["rows"]] and "P-1" in [x["id"] for x in got["rows"]]


def test_a_total_given_once_or_after_a_short_page_is_still_held_to(tmp_path):
    g = gate(tmp_path)
    answers(g, {"products": [row("a"), row("b")], "pages": 2, "total": 4}, {"products": [row("d")], "pages": 2})
    refused(g, "`total` is 4, and 3 came", total=[])
    answers(g, {"products": [row("a")], "pages": 2, "total": 4}, {"products": [row("c"), row("d")], "pages": 2, "total": 4})
    refused(g, "`total` is 4, and 3 came", total=[])


def test_a_page_of_rows_added_in_front_is_read_again(tmp_path):
    for read in (lambda g: ask(g, total=[])["count"] == 4, lambda g: len(sync(g.ex, g.b, g.up)["loaded"]) == 3):
        g = gate(tmp_path, {f"P-{i}": {"stage": "live", "stock": 1} for i in range(1, 4)}, size=1)
        g.shop.after[1] = lambda g=g: setattr(g.shop, "products", {"P-0": {"stage": "live", "stock": 1}, **g.shop.products})
        assert read(g)


def test_an_empty_last_page_is_the_servers_way_only_if_it_stays_so(tmp_path):
    g = gate(tmp_path)
    end = ({"products": [row("a"), row("b")], "pages": 2}, {"products": [], "pages": 2})
    answers(g, *end)
    assert ask(g, total=[]) == {"count": 2}
    assert "unsteady" not in sync(g.ex, g.b, g.up)
    turns = [*end, {"products": [row("a"), row("c")], "pages": 2}, end[1]] * 2
    g.up.call = lambda name, args: SimpleNamespace(is_error=False, structured_content=turns.pop(0))
    refused(g, "the last page came empty, and the list changed", total=[])
    assert sync(g.ex, g.b, g.up)["unsteady"] == ["Product"]


def test_a_server_that_does_not_turn_the_page_gives_no_answer(tmp_path):
    g = gate(tmp_path)
    g.up.call = lambda name, args: g.real(name, {**args, "page": 1} if name == "list_products" else args)
    refused(g, "page 2 is page 1 again", total=[])
    with pytest.raises(RuntimeError, match="page 2 is page 1 again"):
        sync(g.ex, g.b, g.up)


def test_a_list_that_grows_says_so_and_one_that_shrinks_is_read_again(tmp_path):
    many = {f"P-{i}": {"stage": "live", "stock": 1} for i in range(1, 10)}
    g = gate(tmp_path, many)
    g.shop.after[1] = lambda: setattr(g.shop, "products", {**many, "P-10": {"stage": "live", "stock": 1}})
    assert ask(g, total=[]) == {"count": 10, "changed_while_read": True}
    g = gate(tmp_path, many)                                                          # P-4 to P-6 are now on the first page
    g.shop.after[1] = lambda: setattr(g.shop, "products", {k: v for k, v in many.items() if k not in ("P-1", "P-2", "P-3")})
    assert ask(g, total=[]) == {"count": 6}


def answers(g, *pages):
    """The list tool answers these, page after page, each time it is read."""
    g.up.call = lambda name, args: SimpleNamespace(is_error=False, structured_content=pages[args.get("page", 1) - 1])


def row(i, **more):
    return {"id": i, "stage": "live", "stock": 1, **more}


def test_an_answer_that_is_visibly_not_whole_is_none(tmp_path):
    g = gate(tmp_path)
    answers(g, {"products": [row("a")], "pages": 3}, {"products": [], "pages": 3}, {"products": [row("b")], "pages": 3})
    refused(g, "page 2 of 3 came empty", total=[])
    answers(g, {"products": [row("a"), row("b")], "pages": 2, "total": 4}, {"products": [row("c")], "pages": 2, "total": 4})
    refused(g, "rows are missing (`total` is 4, and 3 came)", total=[])
    answers(g, {"products": [row("a"), row("b")], "pages": 2, "total": 9000}, {"products": [row("c")], "pages": 2, "total": 9000})
    assert ask(g, total=[]) == {"count": 3}                                           # a sum of money, not a number of rows
    answers(g, {"products": [row("a")], "pages": 2}, {"products": [row("b")], "pages": 1})
    refused(g, "got shorter while it was read", total=[])
    answers(g, {"products": [row("a"), row("a", stock=7)], "pages": 1})
    refused(g, "two rows with `id` a on one page", total=["stock"])
    answers(g, {"products": [row("a"), {"stock": 5}], "pages": 1})
    refused(g, "a row with no `id`", total=["stock"])
    answers(g, {"products": [row("a")], "pages": "1", "total": 1, "has_more": "false", "next_cursor": ""})
    assert ask(g, total=[]) == {"count": 1}


@pytest.mark.parametrize("sign", [{"pages": 5}, {"pages": "5"}, {"total_pages": 5}, {"has_more": True}, {"next_cursor": "abc"},
                                  {"nextPageToken": "t"}, {"total": 400}])
def test_a_list_the_binding_takes_for_whole_that_says_it_is_not(tmp_path, sign):
    t = tools()
    g = gate(tmp_path, bound=t)
    g.b.sync["Product"] = {"list": "list_products", "id": "id", "query": True}
    g.server = build_proxy(g.ex, g.b, g.up, lambda: "t-dana")
    answers(g, {"items": [row("a")], **sign})
    refused(g, "missing" if "total" in sign else "says there is more than it gave", total=[])


@pytest.mark.parametrize("args, need", [({"cursor": {}}, ()), ({"limit": {}, "offset": {}}, ()), ({"pageToken": {}}, ()), ({"page_size": {}}, ()), ({"maxResults": {}}, ()), ({"nextCursor": {}}, ()),
                                        ({"account": {}}, ("account",))])
def test_a_list_tool_that_may_give_a_part_or_needs_more_is_not_offered_as_a_question(args, need):
    server = {"l": SimpleNamespace(input_schema={"properties": args, "required": list(need)}, annotations=None)}
    said = lists.tool_problems({"A": {"list": "l", "id": "id", "query": True}}, {"l"}, server)
    assert len(said) == 1 and next(iter(args)) in said[0]
    assert lists.tool_problems({"A": {"list": "l", "id": "id"}}, {"l"}, server) == []           # only `--sync`: as before


def test_a_shown_value_is_of_its_kind_and_an_id_that_is_a_number_can_be_asked_about(tmp_path):
    g = gate(tmp_path)
    for bad in ({"name": {"secret": 1}}, {"stock": 5.5}):
        answers(g, {"products": [row("a", **bad)], "pages": 1})
        refused(g, "is not a valid", show=list(bad))
        refused(g, "is not a valid")
    answers(g, {"products": [row(5), row(6)], "pages": 1})
    assert ask(g, where={"id": 5}, show=[]) == ask(g, where={"id": {"in": ["5"]}}, show=[]) == {"count": 1, "rows": [{"id": 5}]}


def test_huge_numbers_are_added_exactly(tmp_path):
    g = gate(tmp_path)
    answers(g, {"products": [row("a", stock=10**400), row("b", stock=3), row("c", stock=-10**400)], "pages": 1})
    assert ask(g, total=["stock"])["total"] == {"stock": 3}
    assert ask(g, where={"stock": {"at_least": 10**400}}, total=[]) == {"count": 1}
    answers(g, {"products": [row("a", price=10**400), row("b", price=0.5)], "pages": 1})
    refused(g, "too large to give", total=["price"])


@pytest.mark.parametrize("row, question, says", [
    ({"stage": "live", "stock": "many"}, {"total": ["stock"]}, "P-9 has stock='many'"),
    ({"stage": "lost", "stock": 1}, {"where": {"stage": "live"}}, "P-9 has stage='lost'"),
    ({"stage": "live"}, {"total": ["stock"]}, "does not give every row's stock"),
    ({"stage": "live"}, {"show": ["stock"]}, "does not give every row's stock")])
def test_a_row_that_cannot_be_judged_is_not_left_out_in_silence(tmp_path, row, question, says):
    g = gate(tmp_path, {"P-1": {"stage": "live", "stock": 1}, "P-9": row})
    refused(g, says, **question)
    assert ask(g, total=[]) == {"count": 2}                                           # a question that does not need it


# -- the question itself ------------------------------------------------------------------------------------
@pytest.mark.parametrize("question, says", [
    ({"where": {"colour": "red"}}, "has no property 'colour'"), ({"show": ["colour"]}, "has no property"), ({"total": ["colour"]}, "has no property"),
    ({"where": {"stage": "sold"}}, "not 'sold'"), ({"where": {"stock": "5"}}, "stock is an integer"), ({"where": {"stock": True}}, "stock is an integer"),
    ({"where": {"stock": {"at_least": 1.5}}}, "stock is an integer"),
    ({"where": {"stock": {"over": 5}}}, "over is not a test"), ({"where": {"stock": {}}}, "is not a test"),
    ({"where": {"stock": {"contains": "5"}}}, "looks for text"), ({"where": {"name": {"at_least": "a"}}}, "compares numbers and times"),
    ({"where": {"stock": {"in": 5}}}, "takes a list"), ({"where": {"made": "soon"}}, "made is a datetime"),
    ({"total": ["name"]}, "adds up numbers"), ({"where": ["stage"]}, "`where` is an object"), ({"total": "stock"}, "are lists of property names")])
def test_a_question_that_does_not_fit_is_refused_before_anything_is_read(tmp_path, question, says):
    g = gate(tmp_path)
    refused(g, says, **question)
    assert g.shop.asked == []


def test_a_hidden_property_cannot_be_shown_filtered_on_or_summed(tmp_path):
    g = gate(tmp_path)
    g.ex.may_read = lambda obj, prop, who: prop != "stock"
    for q in ({"show": ["stock"]}, {"where": {"stock": {"at_least": 5}}}, {"total": ["stock"]}):
        assert "Product.stock is hidden from you" in refused(g, "hidden", **q)
    assert all("stock" not in r for r in ask(g)["rows"]) and "stock" not in refused(g, "has no property", show=["x"])
    g.ex.may_read = lambda obj, prop, who: prop is not None
    refused(g, "Product is hidden from you", total=[])
    assert g.shop.asked == [1, 2, 3, 4]                                               # only for the one that was answered


def test_a_caller_nobody_knows_reads_nothing_and_a_question_is_logged_and_records_nothing(tmp_path):
    g = gate(tmp_path)
    before = sorted(g.ex.store.streams()) if hasattr(g.ex.store, "streams") else None
    g.server = build_proxy(g.ex, g.b, g.up, lambda: "t-dana", audit=tmp_path / "a.jsonl")
    ask(g, total=[])
    e = json.loads((tmp_path / "a.jsonl").read_text())
    assert (e["tool"], e["caller"], e["gated"]) == ("list_products_query", "dana", False)
    assert before is None or sorted(g.ex.store.streams()) == before
    assert g.ex.state("P-2") is None
    g.server = build_proxy(g.ex, g.b, g.up, lambda: "t-nobody")
    refused(g, "Unknown or missing credentials", total=[])


def test_numbers_sent_as_text_are_numbers_here_too(tmp_path):
    t = tools()
    t["list_products"]["text_numbers"] = True
    g = gate(tmp_path, {"P-1": {"stage": "live", "stock": "4"}, "P-2": {"stage": "live", "stock": "30"}}, bound=t)
    assert ask(g, where={"stock": {"at_least": 5}}, total=["stock"], show=["stock"]) == {
        "count": 1, "total": {"stock": 30}, "rows": [{"id": "P-2", "stock": 30}]}
    r = sync(g.ex, g.b, g.up)
    assert r["refreshed"] == ["P-1"] and r["loaded"] == ["P-2"] and r["unreadable"] == []           # and for `--sync`
    g.shop.products["P-1"]["stock"] = "--5"
    refused(g, "P-1 has stock='--5'", total=["stock"])


# -- what is offered ------------------------------------------------------------------------------------------
def offered(g):
    async def go():
        async with Client(g.server) as c:
            return {t.name: t for t in (await c.list_tools()).tools}
    return asyncio.run(go())


def test_the_question_is_offered_where_the_binding_says_so_with_or_without_the_list(tmp_path):
    t = offered(gate(tmp_path))["list_products_query"]
    assert t.annotations.read_only_hint and "one of live, retiring, retired" in json.dumps(t.input_schema)
    assert "list_products_query" not in offered(gate(tmp_path, spec={k: v for k, v in PAGED.items() if k != "query"}))
    only = tools()
    del only["list_products"]
    g = gate(tmp_path, bound=only)
    assert g.problems == [] and "list_products" not in offered(g) and ask(g, total=[]) == {"count": 10}


@pytest.mark.parametrize("spec, says", [
    ({"list": "list_products", "id": "id", "items": "products", "query": True}, "it may answer with a part"),
    ({**PAGED, "page": "sheet"}, "takes no `sheet` argument"), ({**PAGED, "list": "list_all"}, "does not offer")])
def test_a_binding_the_server_does_not_bear_out_is_refused(tmp_path, spec, says):
    assert any(says in p and "Fix:" in p for p in gate(tmp_path, spec=spec).problems)


def test_a_tool_of_that_name_or_one_that_writes_is_refused():
    server = {n: SimpleNamespace(input_schema={}, annotations=SimpleNamespace(read_only_hint=r)) for n, r in (("l", False), ("l_query", True))}
    said = lists.tool_problems({"A": {"list": "l", "id": "id", "query": True}, "B": {"list": "l", "id": "id", "query": True}}, {}, server)
    assert [any(w in p for p in said) for w in ("read-only", "of its own", "twice, for B")] == [True] * 3


@pytest.mark.parametrize("spec, says", [
    ({"list": "l"}, "maps Product to"), ({"list": "l", "id": "id", "cursor": "c"}, "maps Product to"), ({"list": "l", "id": 3}, "is a name"),
    ({"list": "l", "id": "id", "query": "yes"}, "not true or false"), ({"list": "l", "id": "id", "page": "page"}, "go together")])
def test_a_list_described_badly_is_refused_with_a_fix(tmp_path, spec, says):
    f = tmp_path / "w.yaml"
    f.write_text(yaml.safe_dump({"upstream": {"command": ["x"]}, "tools": tools(), "sync": {"Product": spec}}))
    with pytest.raises(SystemExit, match=says) as e:
        Binding.load(f)
    assert "Fix:" in str(e.value)


# -- `--sync` -------------------------------------------------------------------------------------------------
def five(raw):
    facts(raw)
    raw["world"]["fixtures"] = [{"Product": {"id": i, "stage": "live", "stock": 1}} for i in ("P-1", "P-5", "P-9")]


def test_sync_reads_every_page(tmp_path):
    g = gate(tmp_path, {f"P-{i}": {"stage": "live", "stock": i} for i in range(1, 6)}, size=2, edit=five)
    r = sync(g.ex, g.b, g.up)
    assert (r["loaded"], r["refreshed"], r["missing"]) == (["P-2", "P-3", "P-4"], ["P-5"], ["P-9"])


@pytest.mark.parametrize("which, says", [("P-5", "drift"), ("P-4", "loaded")])
def test_sync_records_one_that_moved_to_a_page_already_read(tmp_path, which, says):
    g = gate(tmp_path, {f"P-{i}": {"stage": "live", "stock": 1} for i in range(1, 6)}, size=2, edit=five)
    g.shop.products[which]["stage"] = "retired"

    def moves():
        rows = dict(g.shop.products)
        g.shop.products = {which: rows.pop(which), **rows}
    g.shop.after[1] = moves
    r = sync(g.ex, g.b, g.up)
    assert r["missing"] == ["P-9"] and "unsteady" not in r and which in json.dumps(r[says])


def test_sync_of_a_list_that_keeps_moving_calls_nothing_missing_and_says_so(tmp_path):
    g = gate(tmp_path, {f"P-{i}": {"stage": "live", "stock": 1} for i in range(1, 6)}, size=2, edit=five)

    def call(name, args):
        out = g.real(name, args)
        g.shop.products = dict([list(g.shop.products.items())[-1], *list(g.shop.products.items())[:-1]])
        return out
    g.up.call = call
    r = sync(g.ex, g.b, g.up)
    assert r["unsteady"] == ["Product"] and r["missing"] == []


def test_a_sync_whose_second_reading_fails_records_nothing(tmp_path):
    g = gate(tmp_path, {f"P-{i}": {"stage": "live", "stock": 1} for i in range(1, 6)}, size=2, edit=five)
    g.up.call = lambda name, args: g.real(name, args) if len(g.shop.asked) < 3 else (_ for _ in ()).throw(TimeoutError())
    with pytest.raises(RuntimeError, match="got no answer"):
        sync(g.ex, g.b, g.up)
    assert g.ex.state("P-2") is None and g.ex.store.read("drift:P-9") == []


def test_sync_of_one_page_of_several_records_nothing(tmp_path):
    g = gate(tmp_path, size=2, edit=five, spec={"list": "list_products", "id": "id", "items": "products"})
    with pytest.raises(RuntimeError, match="more than it gave"):
        sync(g.ex, g.b, g.up)
    assert g.ex.state("P-2") is None and proxy.drift_of(g.ex, "P-9") is None and g.ex.store.read("drift:P-9") == []


def test_a_sync_reads_twice_when_rows_moved_though_every_known_one_came_and_keeps_what_either_reading_gave():
    def server(*readings):
        left = [p for r in readings for p in r]
        up = SimpleNamespace(call=lambda name, args: SimpleNamespace(
            is_error=False, structured_content={"products": [{"id": i} for i in left.pop(0)], "pages": 2}))
        up.within = lambda s: up
        return up
    r, unsteady = lists.read_known(server(["ab", "bc"], ["db", "ac"]), "Product", PAGED, ["a"])      # d is new, and was missed
    assert sorted(r.rows) == ["a", "b", "c", "d"] and not unsteady
    r, unsteady = lists.read_known(server(["ab", "bc"], ["da", "ab"], ["ab", "bc"]), "Product", PAGED, ["a"])      # now c is missed
    assert sorted(r.rows) == ["a", "b", "c", "d"] and unsteady


def test_a_sync_calls_missing_only_what_two_sure_readings_lack(tmp_path):
    def readings(*pages):
        left = list(pages)
        up = SimpleNamespace(call=lambda name, args: SimpleNamespace(is_error=False, structured_content=left.pop(0)))
        up.within = lambda s: up
        return up

    def page(ids, pages=2, **more):
        return {"products": [{"id": i} for i in ids], "pages": pages, **more}
    shrank = [page("ab", 3), page("cd", 2)]
    quiet = [page("ab"), page("c")]
    r, unsteady = lists.read_known(readings(*shrank, *quiet, *shrank), "Product", PAGED, ["a", "z"])
    assert unsteady and sorted(r.rows) == ["a", "b", "c", "d"]
    assert not lists.read_known(readings(*shrank, *quiet), "Product", PAGED, ["a"])[1]
    assert not lists.read_known(readings(*quiet, *shrank, *quiet), "Product", PAGED, ["z"])[1]
    assert not lists.read_known(readings(*quiet, *quiet), "Product", PAGED, ["z"])[1]
    short = [page("ab", total=4), page("c", total=4)]
    assert lists.read_known(readings(*short, *short, *short), "Product", PAGED, ["a"])[1]
    whole = {"list": "l", "id": "id"}
    assert lists.read_known(readings({"items": [{"id": "a"}], "total_count": 400}), "Product", whole, ["z"])[1]
    assert not lists.read_known(readings({"items": [{"id": "a"}], "total": 400}), "Product", whole, ["z"])[1]    # may be money
    assert not lists.read_known(readings({"items": [{"id": "a"}], "total": 1}), "Product", whole, ["z"])[1]

    # a row with no id is reported whichever reading gave it, and an empty last page alone does not settle a sync
    bare = {"products": [{"id": "a"}, {"stock": 1}], "pages": 1}
    assert lists.read_known(readings(bare, page("a", 1), page("a", 1)), "Product", PAGED, ["z"])[0].bare == [{"stock": 1}]
    r, unsteady = lists.read_known(readings(page("ab"), page(""), page("ab"), page("c")), "Product", PAGED, ["a"])
    assert sorted(r.rows) == ["a", "b", "c"] and not unsteady


def test_what_the_server_says_of_its_number_of_rows_counts(tmp_path):
    g = gate(tmp_path)
    answers(g, {"products": [row("a"), row("b")], "pages": 2, "total": 3}, {"products": [row("c"), row("d")], "pages": 2, "total": 4})
    assert ask(g, total=[]) == {"count": 4, "changed_while_read": True}
    answers(g, {"products": [row("a")], "pages": 1, "total_count": 400})                 # not a word for a sum of money
    refused(g, "`total_count` is 400, and 1 came", total=[])
