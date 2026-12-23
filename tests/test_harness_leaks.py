"""The harness's leak check finds a surface that shows a caller a value it may not read (ADR-0073 §2).

It seeds the hidden property with a value found nowhere else, writes refusals as every role, and
reads through Execution, MCP and the shell as the role that may not read it.
"""
import pytest
import yaml
from test_bindings import DOMAIN
from test_mcp_server import NOW

from toprope import gaps
from toprope.decl import Domain
from toprope.exec import Execution
from toprope.harness.leaks import leaks


def finance_only(obj, prop, c):
    return prop != "days_since_purchase" or "finance" in c.actor.roles


@pytest.fixture(autouse=True)
def log(tmp_path, monkeypatch):
    monkeypatch.setenv(gaps.ENV, str(tmp_path / "gaps.jsonl"))
    gaps._forget()


def domain():
    return Domain.model_validate(yaml.safe_load(DOMAIN))


def test_an_actions_outcome_carries_the_state_as_the_caller_may_see_it():
    # The check's first finding: an action's outcome carried the whole state it left.
    from test_visibility_reads import SECRET, make_ex
    ex = make_ex()
    out = ex.submit("t-sup", "refund_order", "O-1", {}, "k1")
    assert out.state is not None and SECRET not in str(out.state)


def test_no_surface_leaks_a_hidden_value():
    out = leaks(domain(), finance_only, now=NOW)
    assert out["checked"] == 1 and out["leaks"] == []


def test_a_surface_that_skips_visible_is_caught(monkeypatch):
    monkeypatch.setattr(Execution, "view", lambda self, oid, who: self.state(oid))   # what get_object reads
    out = leaks(domain(), finance_only, now=NOW)
    assert "mcp get_object O-1" in {x["surface"] for x in out["leaks"]}
    assert {x["coordinate"] for x in out["leaks"]} == {"Order.days_since_purchase"}
    assert {x["role"] for x in out["leaks"]} == {"support", "none"}


def test_a_value_that_cannot_be_told_apart_is_listed_as_skipped():
    out = leaks(domain(), lambda obj, prop, c: prop != "status" or "finance" in c.actor.roles, now=NOW)
    assert out["checked"] == 0 and any("Order.status" in s for s in out["skipped"])
