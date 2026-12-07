"""Listing what a caller can do does not reveal an object it may not read (ADR-0073 §2).

Before, `allowed_actions`, `action_options` and `how_to_reach` answered for any object id, so a
caller who may not read an object learned that it exists, its state and what could be done to it.
Now an object the caller may not read is not found there either.
"""
from test_mcp_server import NOW, payload
from test_visibility_reads import IDS, call, make_ex

from toprope.semantics import Actor
from toprope.types import Command


def finance_reads_orders(obj, prop, c):
    return "finance" in c.actor.roles


def test_allowed_actions_on_an_object_the_caller_may_not_read_are_none():
    ex = make_ex(finance_reads_orders)
    system = Actor("system", "system", ("system",))
    assert ex._model.execute(Command(system, "read_age", "O-1", {"days": 3}, "k1", NOW)).status == "ok"
    ex.may_read = lambda *a: True
    assert "refund_order" in ex.allowed_actions("O-1", IDS.resolve("t-sup"))   # support could refund it
    ex.may_read = finance_reads_orders
    assert payload(call(ex, "t-sup", "allowed_actions", {"object_id": "O-1"})) == []
    assert ex.allowed_actions("O-1", IDS.resolve("t-sup")) == []


def test_action_options_on_an_object_the_caller_may_not_read_are_none():
    ex = make_ex(finance_reads_orders)
    assert ex.action_options("O-1", IDS.resolve("t-sup")) == {}
    assert ex.action_options("O-1", IDS.resolve("t-fin")) != {}


def test_how_to_reach_an_object_the_caller_may_not_read_says_no_object():
    ex = make_ex(finance_reads_orders)
    out = payload(call(ex, "t-sup", "how_to_reach", {"object_id": "O-1", "target_state": "refunded"}))
    assert out["reachable"] is False and "No object O-1" in out["reason"]
