"""A refusal shows what the refused caller may read, and names the rest as hidden (ADR-0073 §3).

Before, a precondition's refusal gave the value of every target path its check read (#372), to any
caller, and the attempt log showed that text to anyone who asked. Now a value the caller may not read
is named as hidden, with the roles that may read it, and the check is still quoted.
"""
import json

from test_mcp_server import NOW, payload
from test_visibility_reads import FIN, SECRET, SUP, call, finance_only, make_ex

from toprope.identity import Caller, StaticIdentity
from toprope.semantics import Actor
from toprope.types import Command

ROB = Actor("rob", "person", ("support",))


def recorded(rule=finance_only):
    ex = make_ex(rule)
    ex.identity = StaticIdentity({"t-sup": Caller(SUP), "t-fin": Caller(FIN), "t-rob": Caller(ROB)})
    system = Actor("system", "system", ("system",))
    assert ex._model.execute(Command(system, "read_age", "O-1", {"days": int(SECRET)}, "k0", NOW)).status == "ok"
    return ex


def test_a_refusal_names_a_hidden_value_as_hidden_and_still_quotes_the_check():
    ex = recorded()
    out = ex.submit("t-sup", "refund_order", "O-1", {}, "k1")
    assert out.status == "denied" and out.code == "within-window"
    assert SECRET not in out.reason
    assert "`target.days_since_purchase <= 30`" in out.reason
    assert "target.days_since_purchase is hidden from you" in out.reason


def test_a_refusal_names_the_roles_the_declaration_lets_read_it():
    ex = recorded(rule=None)
    ex.d.objects["Order"].properties["days_since_purchase"].read = ["finance"]   # stage 2's declaration
    out = ex.submit("t-sup", "refund_order", "O-1", {}, "k1")
    assert SECRET not in out.reason and "(readable by: finance)" in out.reason


def test_the_actions_a_caller_is_shown_do_not_leak_it_either():
    ex = recorded()
    options = ex.action_options("O-1", Caller(SUP))
    assert SECRET not in json.dumps(options) and "hidden from you" in options["refund_order"][1]


def test_another_callers_refusal_is_not_shown_to_one_who_may_not_read_its_values():
    ex = recorded(rule=None)                                  # sam's refusal was written with the value
    assert SECRET in ex.submit("t-sup", "refund_order", "O-1", {}, "k1").reason
    ex.may_read = finance_only
    text = json.dumps(payload(call(ex, "t-rob", "attempts", {"object_id": "O-1"})))
    assert SECRET not in text and "hidden" in text
    assert SECRET in json.dumps(payload(call(ex, "t-sup", "attempts", {"object_id": "O-1"})))   # its own
