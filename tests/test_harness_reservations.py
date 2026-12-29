"""The harness expects the refusals reservations give (ADR-0062 §2): a `blocks` action on an object
something holds, and a claim on a key at `capacity`. Before, it expected those cases to succeed."""
from toprope.decl import Domain
from toprope.harness import Harness


def rooms_domain() -> dict:
    """Meeting rooms: one held booking per room, and a room with a held booking cannot be closed."""
    return {
        "domain": "rooms", "version": 1,
        "purpose": {"problem": "A room is never double-booked, and never closed under a booking."},
        "roles": ["keeper"],
        "objects": {"Room": {"properties": {"state": {"enum": ["open", "closed"]}}},
                    "Booking": {"properties": {"state": {"enum": ["held", "released"]}}}},
        "links": {"room": {"from": "Booking", "to": "Room", "cardinality": "many-to-one", "required": True}},
        "actions": {
            "close_room": {"description": "Close the room.", "actor": ["keeper"], "target": "Room"},
            "hold": {"description": "Hold the booking.", "actor": ["keeper"], "target": "Booking"},
            "release": {"description": "Release the booking.", "actor": ["keeper"], "target": "Booking"},
        },
        "transitions": {
            "Room": {"field": "state", "matrix": {"open": {"close_room": "closed"},
                                                  "closed": {"close_room": {"deny": "Already closed."}}}},
            "Booking": {"field": "state", "matrix": {"released": {"hold": "held", "release": {"deny": "Not held."}},
                                                     "held": {"release": "released", "hold": {"deny": "Already held."}}}},
        },
        "reservations": {"one-per-room": {"on": "Booking", "key": "target.room", "while_in": ["held"],
                                          "capacity": 1, "blocks": ["close_room"]}},
        "world": {"fixtures": [
            {"Room": {"id": "R-1", "state": "open"}},
            {"Booking": {"id": "B-1", "state": "held", "room": "R-1"}},
            {"Booking": {"id": "B-2", "state": "released", "room": "R-1"}},
        ]},
    }


def test_the_harness_expects_the_refusals_reservations_give():
    h = Harness(Domain.model_validate(rooms_domain()), levels=("model", "execution"))
    expect = {c.id: c.expect for c in h.planner.cases()}
    assert expect["cell:Room.open.close_room.keeper"]["code"] == "reservation"       # B-1 holds R-1
    assert expect["cell:Booking.released.hold.keeper"]["code"] == "reservation"      # R-1 is at capacity
    assert expect["unheld:cell:Room.open.close_room.keeper"]["status"] == "ok"        # the cell, with nothing held
    assert "unheld:cell:Booking.released.hold.keeper" not in expect                   # the holder is another booking
    r = h.run(explore_examples=0, races=False, mechanical=0)
    assert r.ok, [(f.kind, f.case) for f in r.findings]


def test_referrers_of_another_object_keep_the_claims():
    """The harness runs each case in a world of its own then, with the claims its objects hold (ADR-0077 §3)."""
    raw = rooms_domain()
    raw["actions"]["hold"].setdefault("preconditions", []).append(
        {"id": "few", "reason": "At most 5.", "check": "count(referrers('room', target.room), b, b.state == 'held') <= 5"})
    r = Harness(Domain.model_validate(raw), levels=("model", "execution")).run(explore_examples=0, races=False)
    assert r.ok, r.findings[:3]
