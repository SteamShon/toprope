"""Settings a domain opens, and optional stages (ADR-0069 §2, §2a; umbrella #335).

Before, an operator that needed a looser value (a longer refund window) or a step the domain did
not take had to copy the domain. Now the domain opens a knob with a range; a policy sets or
narrows it, never widens it; and the harness runs the domain at the range's bounds, so a domain
guarantee that holds only at the default is caught.
"""
import pytest

from toprope.decl import load_domain
from toprope.exec import Execution
from toprope.harness import run_harness
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.types import Actor
from toprope.store import MemoryEventStore

DOMAIN = """
domain: refunds
version: 1
roles: [support]
settings:
  window_days: {type: integer, min: 1, max: 30, default: 7, says: Days after purchase a refund is allowed.}
  review_first: {type: boolean, default: false, says: A second person reviews each refund.}
objects:
  Order:
    description: A paid order.
    properties:
      status: {enum: [paid, in_review, refunded]}
      days_since_purchase: {type: integer}
actions:
  refund_order:
    description: Refund a paid order.
    actor: [support]
    target: Order
    preconditions:
      - id: within-window
        check: target.days_since_purchase <= settings.window_days
        reason: Refunds are allowed only within the window.
    event: OrderRefunded
  send_to_review:
    description: Send a refund to review.
    actor: [support]
    target: Order
    event: SentToReview
transitions:
  Order:
    field: status
    matrix:
      paid:      {refund_order: {to: refunded, unless: review_first}, send_to_review: {to: in_review, when: review_first}}
      in_review: {refund_order: refunded, send_to_review: {deny: "Already in review."}}
      refunded:  {refund_order: {deny: "Already refunded."}, send_to_review: {deny: "Already refunded."}}
world:
  fixtures:
    - Order: {id: O-3, status: paid, days_since_purchase: 3}
    - Order: {id: O-10, status: paid, days_since_purchase: 10}
"""


def _files(tmp_path, policy=None, domain=DOMAIN):
    (tmp_path / "refunds.domain.yaml").write_text(domain)
    if policy is None:
        return tmp_path / "refunds.domain.yaml"
    p = tmp_path / "shop.policy.yaml"
    p.write_text("policy: shop\nfor: refunds@1\nfrom: refunds.domain.yaml\n" + policy)
    return p


def _submit(path, action, target):
    ex = Execution(load_domain(path), MemoryEventStore(),
                   StaticIdentity({"s": Caller(Actor("sam", "person", ("support",)))}))
    ex.seed_world()
    return ex.submit("s", action, target, idempotency_key=f"{action}:{target}")


def test_a_policy_sets_a_value_the_domain_opens(tmp_path):
    assert _submit(_files(tmp_path), "refund_order", "O-10").code == "within-window"
    shop = _files(tmp_path, "settings: {window_days: 14}\n")
    assert _submit(shop, "refund_order", "O-10").ok
    st = load_domain(shop).settings["window_days"]
    assert (st.value, st.min, st.max, st.set_by) == (14, 14, 14, "policy shop")


def test_a_policy_cannot_widen_a_setting_and_stacked_ranges_must_meet(tmp_path):
    with pytest.raises(ValueError, match=r"asks `window_days` for 60\.\.60, outside 1\.\.30 set by domain"):
        load_domain(_files(tmp_path, "settings: {window_days: 60}\n"))
    _files(tmp_path, "settings: {window_days: {min: 1, max: 10}}\n")
    client = tmp_path / "client.policy.yaml"
    client.write_text("policy: client\nfor: shop@1\nfrom: shop.policy.yaml\nsettings: {window_days: 20}\n")
    with pytest.raises(ValueError, match="outside 1..10 set by policy shop"):
        load_domain(client)
    with pytest.raises(ValueError, match="sets `refund_days`, which the domain does not open"):
        load_domain(_files(tmp_path, "settings: {refund_days: 3}\n"))


def test_an_optional_stage_is_off_unless_the_operator_turns_it_on(tmp_path):
    out = _submit(_files(tmp_path), "send_to_review", "O-3")
    assert out.code == "matrix" and "Off for this operator" in out.reason
    reviewed = _files(tmp_path, "settings: {review_first: true}\n")
    assert _submit(reviewed, "send_to_review", "O-3").ok
    assert _submit(reviewed, "refund_order", "O-3").code == "matrix"


def test_the_harness_runs_the_domain_at_each_open_bound(tmp_path):
    # A scenario that holds at the default window (7) and not at its upper bound (30).
    scenario = """scenarios:
  - id: day-ten-is-late
    given: {from_world: O-10}
    steps:
      - {actor: {role: support}, do: refund_order, target: O-10, expect: {denied_by: within-window}}
"""
    r = run_harness(load_domain(_files(tmp_path, domain=DOMAIN + scenario)), levels=("model",), races=False)
    assert not r.ok
    assert any(f.case.startswith("[settings ") and "window_days=30" in f.case for f in r.findings)
    assert "review_first=True, window_days=30" in r.coverage["settings"]["corners"]
    # An operator that fixes the window has no open bound left, and its own value passes.
    r = run_harness(load_domain(_files(tmp_path, "settings: {window_days: 7}\n", domain=DOMAIN + scenario)),
                    levels=("model",), races=False)
    assert not [f for f in r.findings if "window_days" in f.case]


def test_a_refusal_quotes_the_rule_as_declared_and_says_the_settings_value(tmp_path):
    # Before, the fix quoted the check after the value was put in: `... <= 7`, or for a boolean
    # setting `true == false or ...`. Now it quotes `settings.window_days` and says its value here.
    out = _submit(_files(tmp_path, "settings: {window_days: 5}\n"), "refund_order", "O-10")
    assert out.code == "within-window"
    assert "`target.days_since_purchase <= settings.window_days` holds (here settings.window_days is 5)" in out.reason


def test_a_check_rule_also_quotes_the_setting_as_declared(tmp_path):
    rule = "rules:\n  late-refund:\n    on: Order.refunded\n    requires: {check: target.days_since_purchase <= settings.window_days}\n    reason: Refunds are allowed only within the window.\n"
    out = _submit(_files(tmp_path, domain=DOMAIN.replace("    preconditions:\n      - id: within-window\n        check: target.days_since_purchase <= settings.window_days\n        reason: Refunds are allowed only within the window.\n", "") + rule),
                  "refund_order", "O-10")
    assert out.code == "late-refund", out
    assert "`target.days_since_purchase <= settings.window_days` holds (here settings.window_days is 7)" in out.reason


def test_a_policy_or_setting_error_is_its_message_once_without_pydantics_wrapper(tmp_path):
    # Before, these came wrapped: "1 validation error for Domain\n  Value error, … [type=value_error,
    # input_value=…]\n    For further information visit https://errors.pydantic.dev/…".
    for policy in ("settings: {window_days: 60}\n", "roles: [finance]\n", "preconditions: {refund_order: [{id: x}]}\n"):
        with pytest.raises(ValueError) as e:
            load_domain(_files(tmp_path, policy))
        text = str(e.value)
        assert "validation error" not in text and "errors.pydantic.dev" not in text and "input_value" not in text, text
        assert "Fix:" in text, text
