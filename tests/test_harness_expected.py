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


HELD = "count(referrers('room', target.room), b, b.state == 'held') <= 1"


def few_held(how: str):
    """A rule, or who may act, counts what is held: the case that tries the capacity must pass it too."""
    def change(raw):
        if how == "rule":
            raw["rules"] = {"few": {"on": "Booking.held", "requires": {"check": HELD}, "reason": "Few."}}
        else:
            raw["actions"]["hold"]["actor"] = [{"role": "keeper", "where": HELD}]
    return change


def closes_with_two(raw: dict) -> None:
    raw["rules"] = {"two": {"on": "Room.closed", "requires": {"check": "count(referrers('room')) >= 2"}, "reason": "Two."}}


CORRECT = {
    "a rule counts what is held": rooms(few_held("rule"), capacity=3),
    "who may act counts what is held": rooms(few_held("where"), capacity=3),
    "a rule counts the bookings of a room to close": rooms(closes_with_two),
    "the same, with no capacity": rooms(closes_with_two, capacity=None),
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


def test_a_claim_waits_across_a_restart_and_for_an_object_an_action_makes(tmp_path):
    from toprope.semantics.types import Actor, Command
    from toprope.store.sqlite import SQLiteEventStore
    raw = rooms(bookings_first)
    raw["actions"]["open_room"] = {"description": "Open a room.", "actor": ["keeper"], "creates": "Room"}
    raw["transitions"]["Room"]["initial"] = "open"
    d, booking = Domain.model_validate(raw), {"id": "B-1", "state": "held", "room": "R-1"}

    def opened():
        return ReferenceModel(d, SQLiteEventStore(str(tmp_path / "e.db")), seed_world=False)
    assert opened().seed("Booking", booking, only_if_new=True)
    m = opened()
    assert not m.seed("Booking", booking, only_if_new=True)          # the examples again, as at every start
    assert m.execute(Command(Actor("k", "person", ("keeper",)), "open_room", "R-1", {})).ok
    assert m.reservation("one-per-room", "R-1")[1] == {"B-1"}


def test_a_late_claim_is_made_when_a_command_claims_the_key_meanwhile():
    from toprope.semantics.model import SYSTEM
    from toprope.store import MemoryEventStore

    class Busy(MemoryEventStore):
        def append(self, stream, version, events):
            if stream == "reservation:one-per-room:R-1" and version == 0 and events[0].payload["holder"] == "B-1":
                super().append(stream, 0, [m._res_event("Claimed", "one-per-room", "R-1", "B-9", SYSTEM.ref())])
            return super().append(stream, version, events)
    m = ReferenceModel(Domain.model_validate(rooms(bookings_first)), Busy(), seed_world=False)
    m.seed("Booking", {"id": "B-1", "state": "held", "room": "R-1"})
    m.seed("Room", {"id": "R-1", "state": "open"})
    assert m.reservation("one-per-room", "R-1")[1] == {"B-1", "B-9"}


def test_a_race_starts_both_actions_from_one_world(monkeypatch):
    raw = rooms()
    raw["actions"]["paint"] = {"description": "Paint it.", "actor": ["keeper"], "target": "Room"}
    raw["transitions"]["Room"]["matrix"]["open"]["paint"] = raw["transitions"]["Room"]["matrix"]["closed"]["paint"] = "open"
    h = Harness(Domain.model_validate(raw), levels=("model", "execution"))
    met = []
    monkeypatch.setattr(h, "_serial", lambda n, a, b: met.append((h._world_of(a), h._world_of(b))) or (None, None))
    h.races(h.planner.cases())
    assert met and all(a == b for a, b in met)


def test_an_agent_a_precondition_refuses_is_tried():
    raw = shop(**rule("Product.live", roles=["clerk"]))
    raw["actions"]["publish"]["preconditions"] = [{"id": "person", "check": "actor.kind == 'person'", "reason": "A person."}]
    assert expected(raw)["rule-agent:Product.draft.publish.clerk"]["code"] == "person"
    assert Harness(Domain.model_validate(raw)).run(explore_examples=0, races=False).ok


def test_growing_the_world_stops_at_its_bound(monkeypatch):
    from toprope.harness import world
    tried = []
    run = world.Bench.run
    monkeypatch.setattr(world.Bench, "run", lambda self, *a, **k: tried.append(1) or run(self, *a, **k))
    monkeypatch.setattr(world, "MAX_GROWTH_ATTEMPTS", 5)
    world.grow_world(Domain.model_validate(limit("params.stock <= 50")))
    few = len(tried)
    monkeypatch.setattr(world, "MAX_GROWTH_ATTEMPTS", 50_000)
    world.grow_world(Domain.model_validate(limit("params.stock <= 50")))
    assert few < len(tried) - few


def test_a_refusal_that_another_command_overtook_is_decided_again():
    """The check leads back to the object itself: read before the other command, and once more after it."""
    from toprope.semantics.model import ReferenceModel
    from toprope.semantics.types import Actor, Command
    d = Domain.model_validate(rooms(few_held("where"), capacity=3))
    model, keeper = ReferenceModel(d), Actor("k", "person", ("keeper",))
    held = [b for b in d.model_dump(by_alias=True)["world"]["fixtures"] if "Booking" in b]
    target = next(b["Booking"]["id"] for b in held if b["Booking"]["state"] != "held")
    real, told = model.interp.scan, []

    def scan(kind):
        if not told:
            told.append(kind)                      # the other command, in the middle of this one
            assert model.execute(Command(keeper, "hold", target, {}, "other")).ok
        return real(kind)
    model.interp.scan = scan
    out = model.execute(Command(keeper, "hold", target, {}, "this"))
    assert told and not out.ok and out.state["state"] == "held" == model.state(target)["state"]
    assert out.code == model.execute(Command(keeper, "hold", target, {}, "after")).code
