"""What the harness expects of a correct declaration: it found faults that were not there, or stopped, where an
outcome rule reads a param, a rule or a reservation refuses a creation, or a check leads back to its own type."""
import pytest

from toprope.decl import Domain, validate_domain
from toprope.harness import Harness

OTHERS = "sum(target.store.products, p, p.stock, p.id != target.id) + params.stock <= 12"


def shop(**over) -> dict:
    """Two products in a store, which keeps its products as a list."""
    product = {"properties": {"stock": {"type": "integer"}, "status": {"enum": ["draft", "live"]}}}
    raw = {
        "domain": "shop", "version": 1, "purpose": {"problem": "Stock stays inside its limits."}, "roles": ["clerk", "boss"],
        "objects": {"Store": {"properties": {"name": {"type": "string"}}}, "Product": product},
        "links": {"store": {"from": "Product", "to": "Store", "cardinality": "many-to-one"},
                  "products": {"from": "Store", "to": "Product", "cardinality": "many-to-many"}},
        "actions": {"set_stock": {"description": "Set the stock.", "actor": ["clerk"], "target": "Product",
                                  "params": {"stock": {"type": "integer"}}, "effects": [{"set": {"target.stock": "params.stock"}}]},
                    "publish": {"description": "Publish it.", "actor": ["clerk"], "target": "Product"}},
        "transitions": {"Product": {"field": "status", "initial": "live", "matrix": {
            "draft": {"publish": "live", "set_stock": "draft"}, "live": {"publish": {"deny": "It is live."}, "set_stock": "live"}}}},
        "world": {"fixtures": [{"Store": {"id": "S-1", "name": "a", "products": ["P-1", "P-2"]}},
                               {"Product": {"id": "P-1", "stock": 5, "status": "live", "store": "S-1"}},
                               {"Product": {"id": "P-2", "stock": 5, "status": "draft", "store": "S-1"}}]},
    }
    return {**raw, **over}


def limit(check: str) -> dict:
    raw = shop()
    raw["actions"]["set_stock"]["preconditions"] = [{"id": "limit", "check": check, "reason": "Too many."}]
    return raw


def rule(on: str, **requires) -> dict:
    return {"rules": {"cap": {"on": on, "requires": requires, "reason": "Too many."}}}


def adding(**over) -> dict:
    raw = shop(**over)
    raw["actions"]["add"] = {"description": "Add a product.", "actor": ["clerk"], "creates": "Product",
                             "params": {"stock": {"type": "integer"}, "store": {"ref": "Store"}}}
    return raw


ONE_LIVE = {"reservations": {"one-live": {"on": "Product", "key": "target.store", "while_in": ["live"], "capacity": 1}}}


def grown() -> dict:
    """No example is live, so the harness makes a live product of its own: the sum counts it too."""
    raw = adding(**ONE_LIVE)
    raw["world"]["fixtures"] = [f for f in raw["world"]["fixtures"] if f.get("Product", {}).get("id") != "P-1"]
    raw["actions"]["set_stock"]["preconditions"] = [{"id": "limit", "reason": "Too many.",
        "check": "params.stock + sum(referrers('store', target.store), p, p.stock) <= 12"}]
    return raw


def staged() -> dict:
    """An effect sets the stage a creation starts in: a draft claims nothing."""
    raw = adding(**ONE_LIVE)
    raw["actions"]["add"]["effects"] = [{"set": {"new.status": "'draft'"}}]
    return raw


CORRECT = {
    "an object the harness makes": grown(),
    "an effect sets the first stage": staged(),
    "a rule reads a param": shop(**rule("Product.stock", check="params.stock <= 100")),
    "a rule and a precondition read it": {**limit("params.stock <= 50"), **rule("Product.stock", check="params.stock <= 5")},
    "a list that leads back": limit(OTHERS),
    "a list that leads back, in a rule": shop(**rule("Product.stock", check=OTHERS)),
    "a list that leads back, with a reservation": {**limit(OTHERS), **ONE_LIVE},
    "a rule refuses a creation": adding(**rule("Product.live", check="params.stock <= -5")),
    "a role rule refuses a creation": adding(**rule("Product.live", roles=["boss"])),
    "a reservation refuses a creation": adding(**ONE_LIVE),
}


@pytest.mark.parametrize("case", CORRECT)
def test_a_correct_declaration_has_no_findings(case):
    d = Domain.model_validate(CORRECT[case])
    assert validate_domain(d) == []
    r = Harness(d).run(explore_examples=0, races=False)            # every level: MCP is where it stopped
    assert r.ok, [(f.kind, f.level, f.case, f.detail) for f in r.findings][:3]


def expected(raw: dict) -> dict:
    return {c.id: c.expect for c in Harness(Domain.model_validate(raw), levels=("model",)).planner.cases()}


def test_a_param_case_expects_the_rule_its_own_value_breaks():
    got = expected(CORRECT["a rule and a precondition read it"])
    at = "param:Product.live.set_stock.clerk@P-1:stock="
    assert got[at + "2"]["status"] == "ok" and got[at + "7"]["code"] == "cap"
    assert got[at + "1000"]["code"] == "cap"                       # both refuse it: the rule comes first


def test_a_creation_expects_the_code_of_what_refuses_it():
    assert expected(CORRECT["a role rule refuses a creation"])["create:add.clerk"]["code"] == "cap"
    assert expected(CORRECT["a role rule refuses a creation"])["create:add.boss"]["code"] == "actor"
    assert expected(CORRECT["a reservation refuses a creation"])["create:add.clerk"]["code"] == "reservation"


def test_a_level_that_skips_a_rule_over_a_param_is_found():
    d = Domain.model_validate(CORRECT["a rule reads a param"])
    drifted = Domain.model_validate(shop())
    r = Harness(d, levels=("model", "execution"), implementation=drifted).run(explore_examples=0, races=False)
    assert {f.level for f in r.findings if f.kind == "expectation"} == {"execution"}
