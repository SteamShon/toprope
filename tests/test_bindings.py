"""A company's binding on a shared domain (ADR-0071 §1).

Before, who holds a role, which system an action runs in and which source an observed fact comes
from were scattered across the identity provider, each effect's `call` and host code; nothing
checked them in one place. A binding names them, on a domain or a policy, and can loosen nothing.
"""
import pytest

from toprope.decl import binding_of, load_domain

DOMAIN = """domain: refunds
version: 1
roles: [support, finance]
objects:
  Order:
    description: An order a customer may ask to refund.
    properties:
      status: {enum: [paid, refunded]}
      days_since_purchase: {type: integer, observed: {by: read_age, fresh_for: {hours: 1}}}
actions:
  read_age:
    description: Record how old the order is.
    actor: [system]
    target: Order
    params: {days: {type: integer}}
    effects:
      - set: {target.days_since_purchase: params.days}
  refund_order:
    description: Refund an order.
    actor: [support]
    target: Order
    preconditions:
      - {id: within-window, check: target.days_since_purchase <= 30, reason: Only within 30 days.}
transitions:
  Order:
    field: status
    matrix:
      paid: {read_age: paid, refund_order: refunded}
      refunded: {read_age: refunded, refund_order: {deny: "Already refunded."}}
world:
  fixtures:
    - Order: {id: O-1, status: paid, days_since_purchase: 3}
"""

POLICY = """policy: shop-a
for: refunds@1
from: refunds.domain.yaml
preconditions:
  refund_order:
    - {id: small-shop-window, check: target.days_since_purchase <= 14, reason: Shop A refunds within 14 days.}
"""

BINDING = """binding: shop-a-ops
for: {for_}
from: {from_}
roles:
  support: {{team: cs-tier-2}}
actions:
  refund_order: {{system: payments-api}}
observed:
  Order.days_since_purchase: {{source: orders-db}}
"""


def _files(tmp_path, binding=None, for_="refunds@1", from_="refunds.domain.yaml"):
    (tmp_path / "refunds.domain.yaml").write_text(DOMAIN)
    (tmp_path / "shop-a.policy.yaml").write_text(POLICY)
    (tmp_path / "ops.binding.yaml").write_text(binding or BINDING.format(for_=for_, from_=from_))
    return tmp_path / "ops.binding.yaml"


def test_a_binding_loads_the_layer_it_names_and_carries_its_names(tmp_path):
    d = load_domain(_files(tmp_path))
    assert d.domain == "refunds"
    b = binding_of(d)
    assert b.roles == {"support": {"team": "cs-tier-2"}}
    assert b.actions == {"refund_order": {"system": "payments-api"}}
    assert b.observed == {"Order.days_since_purchase": {"source": "orders-db"}}


def test_a_binding_on_a_policy_keeps_the_policys_rules(tmp_path):
    d = load_domain(_files(tmp_path, for_="shop-a@1", from_="shop-a.policy.yaml"))
    assert [p.id for p in d.actions["refund_order"].preconditions] == ["within-window", "small-shop-window"]
    assert binding_of(d).binding == "shop-a-ops"
    assert binding_of(load_domain(tmp_path / "shop-a.policy.yaml")) is None


@pytest.mark.parametrize("line, says", [
    ("roles:\n  billing: {team: x}\n", "names a role `billing`, which refunds@1 does not declare"),
    ("actions:\n  cancel_order: {system: x}\n", "names an action `cancel_order`, which refunds@1 does not declare"),
    ("observed:\n  Order.status: {source: x}\n", "names `Order.status` as observed"),
])
def test_a_binding_refuses_a_name_the_layer_below_lacks(tmp_path, line, says):
    text = "binding: b\nfor: refunds@1\nfrom: refunds.domain.yaml\n" + line
    with pytest.raises(ValueError) as e:
        load_domain(_files(tmp_path, text))
    assert says in str(e.value) and "Fix:" in str(e.value)


def test_a_binding_cannot_add_a_rule(tmp_path):
    text = ("binding: b\nfor: refunds@1\nfrom: refunds.domain.yaml\npreconditions:\n  refund_order:\n"
            "    - {id: x, check: 'true', reason: x}\n")
    with pytest.raises(ValueError) as e:
        load_domain(_files(tmp_path, text))
    assert "a binding cannot declare `preconditions`" in str(e.value) and "in a policy" in str(e.value)


def test_a_binding_for_another_version_is_refused(tmp_path):
    with pytest.raises(ValueError) as e:
        load_domain(_files(tmp_path, for_="refunds@2"))
    assert "is for refunds@2, but refunds.domain.yaml is refunds@1" in str(e.value)


def test_nothing_builds_on_a_binding(tmp_path):
    _files(tmp_path)
    (tmp_path / "on-top.policy.yaml").write_text(POLICY.replace("for: refunds@1", "for: shop-a-ops@1")
                                                 .replace("from: refunds.domain.yaml", "from: ops.binding.yaml"))
    with pytest.raises(ValueError) as e:
        load_domain(tmp_path / "on-top.policy.yaml")
    assert "is a binding, which only names who and where" in str(e.value)


RUNS_ON = """binding: b
for: refunds@1
from: refunds.domain.yaml
runs_on:
  refund_order: [payments-api/refund-job, ledger-stream/refund-sink]
  read_age: [payments-api/refund-job]
  Order: [orders-db]
"""


def test_runs_on_maps_actions_and_objects_to_running_parts_many_to_many(tmp_path):
    from toprope.decl.binding import carried_by
    b = binding_of(load_domain(_files(tmp_path, RUNS_ON)))
    assert b.runs_on["refund_order"] == ["payments-api/refund-job", "ledger-stream/refund-sink"]
    assert carried_by(b) == {"payments-api/refund-job": ["refund_order", "read_age"],
                             "ledger-stream/refund-sink": ["refund_order"], "orders-db": ["Order"]}


@pytest.mark.parametrize("line, says", [
    ("  Refund: [x]\n", "`runs_on` names `Refund`, which is neither an action nor an object of refunds@1"),
    ("  refund_order: []\n", "`runs_on.refund_order` lists no running part"),
])
def test_runs_on_refuses_a_unit_the_layer_below_lacks_or_an_empty_list(tmp_path, line, says):
    with pytest.raises(ValueError) as e:
        load_domain(_files(tmp_path, "binding: b\nfor: refunds@1\nfrom: refunds.domain.yaml\nruns_on:\n" + line))
    assert says in str(e.value) and "Fix:" in str(e.value)
