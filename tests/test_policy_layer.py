"""An operator's policy on a shared domain (ADR-0069, gaps 1 and 9 of umbrella #335).

Before, an operator's own rules lived in the domain file, so a second operator copied the whole
file. A policy file now names the domain it builds on and adds only what narrows; loading it
gives one declaration, every surface sees it, and a refusal names the policy it came from.
"""
from pathlib import Path

import pytest

from toprope.compose import load_composition
from toprope.decl import load_domain
from toprope.exec import Execution
from toprope.harness import run_harness
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.types import Actor
from toprope.store import MemoryEventStore

REFUNDS = Path(__file__).resolve().parent.parent / "examples/refunds/refunds.domain.yaml"

AGENCY = f"""
policy: careful-shop
for: refunds@1
from: {REFUNDS}
preconditions:
  refund_order:
    - id: within-three-days
      check: target.days_since_purchase <= 3
      reason: This shop refunds within 3 days only.
"""


def _write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return p


def _execution(path):
    ex = Execution(load_domain(path), MemoryEventStore(),
                   StaticIdentity({"s": Caller(Actor("sam", "person", ("support",)))}))
    ex.seed_world()
    return ex


def test_a_policy_narrows_the_domain_and_its_refusal_names_the_policy(tmp_path):
    raw = REFUNDS.read_text().replace("- Order: {id: O-3, status: paid, days_since_purchase: 3}",
                                      "- Order: {id: O-3, status: paid, days_since_purchase: 3}\n"
                                      "    - Order: {id: O-5, status: paid, days_since_purchase: 5}")
    dom = _write(tmp_path, "refunds.domain.yaml", raw)
    pol = _write(tmp_path, "shop.policy.yaml", AGENCY.replace(str(REFUNDS), dom.name))
    d = load_domain(pol)
    assert [p.id for p in d.actions["refund_order"].preconditions] == ["within-window", "within-three-days"]
    assert d.actions["refund_order"].preconditions[1].source.ref == "careful-shop"
    # Day 5: the domain allows it, the policy does not, and says whose rule it is.
    assert _execution(dom).submit("s", "refund_order", "O-5", idempotency_key="k").ok
    shop = _execution(pol)
    out = shop.submit("s", "refund_order", "O-5", idempotency_key="k")
    assert (out.status, out.code) == ("denied", "within-three-days")
    assert "[policy:careful-shop/within-three-days]" in out.reason
    assert "policy careful-shop's, so its owner can change it" in out.reason
    # The domain's own rule still holds under the policy, and names no policy.
    out = shop.submit("s", "refund_order", "O-8", idempotency_key="k8")
    assert out.code == "within-window" and "[policy:" not in out.reason
    # The harness runs on the combination.
    assert run_harness(d, levels=("model",), races=False).ok


def test_a_policy_cannot_widen_the_domain(tmp_path):
    pol = _write(tmp_path, "wide.policy.yaml", AGENCY + "actions:\n  refund_anything: {}\n")
    with pytest.raises(ValueError, match="a policy cannot declare `actions`"):
        load_domain(pol)


def test_a_policy_for_another_version_or_an_unknown_action_is_refused_with_its_fix(tmp_path):
    with pytest.raises(ValueError, match="is for refunds@2, but .* is refunds@1"):
        load_domain(_write(tmp_path, "v2.policy.yaml", AGENCY.replace("refunds@1", "refunds@2")))
    with pytest.raises(ValueError, match="adds preconditions to `cancel_order`, which refunds does not declare"):
        load_domain(_write(tmp_path, "x.policy.yaml", AGENCY.replace("  refund_order:", "  cancel_order:")))


def test_policies_stack_and_each_names_its_own_layer(tmp_path):
    shop = _write(tmp_path, "shop.policy.yaml", AGENCY)
    client = _write(tmp_path, "client.policy.yaml", """
policy: client-x
for: careful-shop@1
from: shop.policy.yaml
rules:
  finance-signs:
    on: Order.refunded
    requires: {roles: [finance]}
    reason: This client's refunds are signed by finance.
""")
    d = load_domain(client)
    assert d.rules["finance-signs"].source.ref == "client-x"
    assert d.actions["refund_order"].preconditions[1].source.ref == "careful-shop"
    out = _execution(client).submit("s", "refund_order", "O-3", idempotency_key="k-O-3")
    assert out.code == "finance-signs" and "[policy:client-x/finance-signs]" in out.reason


def test_a_composition_member_may_be_a_policy(tmp_path):
    _write(tmp_path, "shop.policy.yaml", AGENCY)
    comp = _write(tmp_path, "c.composition.yaml", """
composition: shop
version: 1
members:
  refunds: {declaration: shop.policy.yaml, interface: 1}
""")
    c = load_composition(comp)
    assert [p.id for p in c.domains["refunds"].actions["refund_order"].preconditions][-1] == "within-three-days"
