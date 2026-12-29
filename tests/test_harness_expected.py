"""What the harness expects of a correct declaration: it found faults that were not there, or stopped, where an
outcome rule reads a param, a rule or a reservation refuses a creation, or a check leads back to its own type."""
import pytest

from toprope.decl import Domain, validate_domain
from toprope.harness import Harness
from toprope.semantics.model import ReferenceModel

from test_harness_reservations import rooms_domain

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


def rooms(change=lambda raw: None, **reservation) -> dict:
    raw = rooms_domain()
    raw["reservations"]["one-per-room"].update(reservation)
    change(raw)
    return raw


def bookings_first(raw: dict) -> None:
    raw["world"]["fixtures"] = raw["world"]["fixtures"][1:] + raw["world"]["fixtures"][:1]


def room_lists_bookings(raw: dict) -> None:
    raw["links"]["bookings"] = {"from": "Room", "to": "Booking", "cardinality": "one-to-many"}
    raw["world"]["fixtures"][0]["Room"]["bookings"] = ["B-1", "B-2"]


def two_approve(action: str):
    return lambda raw: raw["actions"][action].update(approvals={"count": 2, "from_role": "keeper"})


def total() -> dict:
    """An invariant over a store's products: a made-up stock must keep it, as the case's own world has it."""
    raw = limit(OTHERS)
    raw["invariants"] = [{"id": "total", "on": "Product", "reason": "Too many.",
                          "check": "sum(target.store.products, p, p.stock, p.id != target.id) + target.stock <= 12"}]
    raw["actions"]["publish"]["preconditions"] = [{"id": "low", "check": "target.stock <= 8", "reason": "Too many."}]
    return raw


def taken(set_: str) -> dict:
    """The key is who took it, or when: an agent takes it as itself, and a time is kept as text."""
    raw = shop(**rule("Product.live", roles=["clerk"]))
    raw["objects"]["Product"]["properties"].update(owner={"type": "string"}, at={"type": "datetime"})
    raw["world"]["fixtures"][1]["Product"].update(owner="clerk-1~agent", at="2026-01-01T00:00:00+00:00")
    raw["actions"]["take"] = {"description": "Take it.", "actor": ["clerk"], "target": "Product",
                              "effects": [{"set": {"target." + set_: "now()" if set_ == "at" else "actor.id"}}]}
    raw["transitions"]["Product"]["matrix"]["draft"]["take"] = "live"
    raw["transitions"]["Product"]["matrix"]["live"]["take"] = {"deny": "It is taken."}
    raw["reservations"] = {"one": {"on": "Product", "key": "target." + set_, "while_in": ["live"], "capacity": 1}}
    return raw


def by_param() -> dict:
    raw = shop()
    raw["actions"]["set_stock"]["actor"] = [{"role": "clerk", "where": "params.stock <= 5"}]
    return raw


CORRECT = {
    "a booking is listed before its room": rooms(bookings_first),
    "a booking is listed before its room, two fit": rooms(bookings_first, capacity=2),
    "the room lists its bookings": rooms(room_lists_bookings),
    "two approve what a reservation refuses": rooms(two_approve("hold")),
    "two approve what a reservation blocks": rooms(two_approve("close_room")),
    "an invariant leads back": total(),
    "an agent's id is the key": taken("owner"),
    "a time is the key": taken("at"),
    "who may act depends on a param": by_param(),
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
    r = Harness(d).run(explore_examples=20)                        # every level: MCP is where it stopped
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


@pytest.mark.parametrize("built", [1, 3, None])
def test_a_level_with_another_capacity_is_found(built):
    """No example comes near two bookings in one room."""
    def free(raw):
        raw["world"]["fixtures"][1]["Booking"]["state"] = "released"
    d, drifted = (Domain.model_validate(rooms(free, capacity=n)) for n in (2, built))
    h = Harness(d, levels=("model", "execution"), implementation=drifted)
    r = h.run(explore_examples=0, races=False)
    assert {f.case for f in r.findings if f.kind == "expectation"} == {f"capacity:one-per-room@{1 if built == 1 else 2}"}


def test_a_capacity_no_case_comes_to_is_a_warning():
    r = Harness(Domain.model_validate(rooms(capacity=1000)), levels=("model",)).run(explore_examples=0, races=False)
    assert r.ok and [w.detail["reason"] for w in r.warnings if w.case == "limit:one-per-room"]


def test_a_rule_that_lets_one_value_through_is_found():
    """The rule refuses the default params, and other values are still tried."""
    d, drifted = (Domain.model_validate(shop(**rule("Product.stock", check=c)))
                  for c in ("params.stock >= 5", "params.stock >= 5 or params.stock == 0"))
    r = Harness(d, levels=("model", "execution"), implementation=drifted).run(explore_examples=0, races=False)
    assert any(f.kind == "expectation" and f.case.endswith("stock=0") for f in r.findings)


def test_an_object_loaded_before_the_one_its_key_goes_through_holds_its_claim():
    m = ReferenceModel(Domain.model_validate(rooms(bookings_first)))
    assert m.reservation("one-per-room", "R-1")[1] == {"B-1"}
    raw = rooms(bookings_first, key="target.room.owner")             # over two objects, the last one loaded last
    raw["objects"]["Owner"] = {"properties": {"name": {"type": "string"}}}
    raw["links"]["owner"] = {"from": "Room", "to": "Owner", "cardinality": "many-to-one"}
    raw["world"]["fixtures"][-1]["Room"]["owner"] = "O-1"
    raw["world"]["fixtures"].append({"Owner": {"id": "O-1", "name": "a"}})
    assert ReferenceModel(Domain.model_validate(raw)).reservation("one-per-room", "O-1")[1] == {"B-1"}
