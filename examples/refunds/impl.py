"""An implementation of the refunds domain that already exists, attached to the harness
(ADR-0060 §5). Its logic is its own: a pure `decide` and `evolve`, written without Toprope.

    toprope-harness --domain examples/refunds/refunds.domain.yaml \
        --surface examples/refunds/impl.py:surface

The harness runs the cell tests, invariants, parity with the declaration's model, exploration and
mutants on it. A refusal names Toprope's code for it: `actor`, `matrix`, or a precondition's id.
"""
from toprope.harness.attach import PureSurface, Refused

WINDOW_DAYS = 7


def decide(command, state):
    if command["action"] != "refund_order":
        return Refused("unknown-action", status="rejected")
    if state is None:
        return Refused("not-found", status="rejected")
    if "support" not in command["actor"]["roles"]:
        return Refused("actor", "Only support refunds orders.")
    if state["status"] == "refunded":
        return Refused("matrix", "This order is already refunded.")
    if state["days_since_purchase"] > WINDOW_DAYS:
        return Refused("within-window", "Refunds are allowed within 7 days of purchase.")
    return [{"type": "OrderRefunded", "order": state["id"]}]


def evolve(state, event):
    if event["type"] == "OrderRefunded":
        return {**state, "status": "refunded"}
    return state


def surface(domain, clock):
    return PureSurface(domain, clock, decide=decide, evolve=evolve)
