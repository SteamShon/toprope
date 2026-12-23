"""The shell shows a person only what they may read (ADR-0073 §2).

Before, the overview, lists, an object's page and its history showed every property of every object
to anyone signed in. Now each goes through `Execution.view`; a hidden property is left out of lists
and named as hidden on the object's page, and an object type a person may not read is not found.
"""
from starlette.testclient import TestClient
from test_mcp_server import NOW
from test_visibility_reads import FIN, SECRET, SUP, finance_only, make_ex

from toprope.identity import Caller, StaticIdentity
from toprope.semantics import Actor
from toprope.shell import COOKIE, build_app
from toprope.types import Command


def browser(rule, token):
    ex = make_ex(rule)
    ex.identity = StaticIdentity({"t-sup": Caller(SUP), "t-fin": Caller(FIN)})
    system = Actor("system", "system", ("system",))
    assert ex._model.execute(Command(system, "read_age", "O-1", {"days": int(SECRET)}, "k0", NOW)).status == "ok"
    c = TestClient(build_app(ex), base_url="http://127.0.0.1:8766")
    assert COOKIE in c.post("/login", data={"token": token}, follow_redirects=False).cookies
    return c


def test_a_hidden_property_is_left_out_of_every_page():
    c = browser(finance_only, "t-sup")
    for path in ("/", "/o/Order", "/o/Order/O-1", "/o/Order/O-1/do/refund_order"):
        assert SECRET not in c.get(path).text, path
    page = c.get("/o/Order/O-1").text
    assert "hidden from you" in page and "paid" in page
    assert "days_since_purchase" not in c.get("/o/Order").text          # no column for it
    assert SECRET in browser(finance_only, "t-fin").get("/o/Order/O-1").text   # finance sees it


def test_an_object_type_a_person_may_not_read_is_not_found():
    c = browser(lambda obj, prop, who: "finance" in who.actor.roles, "t-sup")
    for path in ("/o/Order", "/o/Order/O-1", "/o/Order/O-1/do/refund_order"):
        assert "Not found" in c.get(path).text, path
    assert "O-1" not in c.get("/").text
