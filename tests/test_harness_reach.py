"""The harness exercises every action (ADR-0066 §1): actions on an object with no transition
matrix, string params that must name a role, and preconditions that read `referrers()` all get a
case that runs the action, so a mutant that drops its effect or its role is caught."""
from datetime import UTC, datetime

from toprope.decl import Domain
from toprope.harness import Harness
from toprope.harness.cases import Planner
from toprope.harness.mutants import run_mutants
from toprope.harness.world import grow_world


def signs_domain() -> dict:
    """A town's shop signs: an office stamps a sign, and a new wording is adopted only when every
    posted notice already shows it. Neither object has a transition matrix."""
    return {
        "domain": "shop-signs",
        "version": 1,
        "purpose": {"problem": "A shop sign changes only when the offices agree and every notice shows it."},
        "roles": ["clerk", "fire_office", "zoning_office"],
        "objects": {
            "Shop": {"properties": {
                "wording": {"type": "string"},
                "pending_wording": {"type": "string", "optional": True},
                "stamped_by": {"type": "string", "optional": True}}},
            "Notice": {"properties": {"text": {"type": "string"}}},
        },
        "links": {"posted_for": {"from": "Notice", "to": "Shop", "cardinality": "many-to-one"}},
        "actions": {
            "stamp_sign": {
                "description": "An office stamps the sign in its own name.",
                "actor": ["fire_office", "zoning_office"],
                "target": "Shop",
                "params": {"office": {"type": "string"}},
                "preconditions": [{"id": "own-office", "check": "params.office in actor.roles",
                                   "reason": "An office stamps only in its own name."}],
                "effects": [{"set": {"target.stamped_by": "params.office"}}],
            },
            "adopt_wording": {
                "description": "The pending wording becomes the sign's, once every notice shows it.",
                "actor": ["clerk"],
                "target": "Shop",
                "preconditions": [{"id": "every-notice-shows-it",
                                   "check": "target.pending_wording != null and all(referrers('posted_for'), n, "
                                            "n.text == target.pending_wording)",
                                   "reason": "The wording changes only once every notice shows it."}],
                "effects": [{"set": {"target.wording": "target.pending_wording", "target.pending_wording": "null"}}],
            },
        },
        "world": {"fixtures": [
            {"Shop": {"id": "SH-1", "wording": "Bakery"}},
            {"Notice": {"id": "N-1", "text": "Bakery & Cafe", "posted_for": "SH-1"}},
        ]},
    }


def planned(d: Domain) -> list:
    w = grow_world(d)
    return Planner(w, lambda: datetime.now(UTC)).cases()


def test_an_action_on_an_object_with_no_matrix_gets_a_case_per_role():
    ids = [c.id for c in planned(Domain.model_validate(signs_domain()))]
    for role in ("clerk", "fire_office", "zoning_office"):
        assert f"cell:Shop.None.stamp_sign.{role}" in ids


def test_a_string_param_that_must_name_a_role_is_tried_with_the_role_names():
    cases = [c for c in planned(Domain.model_validate(signs_domain())) if c.id.startswith("admit:Shop.None.stamp_sign")]
    assert {(c.role, c.params["office"]) for c in cases} == {("fire_office", "fire_office"),
                                                            ("zoning_office", "zoning_office")}


def test_a_precondition_reading_referrers_is_met_by_a_property_from_the_world():
    cases = [c for c in planned(Domain.model_validate(signs_domain())) if c.id.startswith("admit:Shop.None.adopt_wording")]
    assert [(c.role, c.instance.data["pending_wording"]) for c in cases] == [("clerk", "Bakery & Cafe")]


def test_every_mutant_of_the_matrix_less_actions_is_caught():
    out = run_mutants(Domain.model_validate(signs_domain()))
    assert out["total"] > 0 and out["survived"] == []


def test_the_joint_explorer_acts_on_an_object_with_no_matrix():
    raw = signs_domain()
    raw["actions"]["rename_shop"] = {
        "description": "The clerk renames the shop.", "actor": ["clerk"], "target": "Shop",
        "params": {"wording": {"type": "string"}}, "effects": [{"set": {"target.wording": "params.wording"}}]}
    raw["world"]["fixtures"][1]["Notice"]["text"] = "Bakery"
    raw["invariants"] = [{"id": "notices-show-the-sign", "on": "Shop", "scope": "cross",
                          "check": "all(referrers('posted_for'), n, n.text == target.wording)",
                          "reason": "Every notice shows the shop's sign."}]
    r = Harness(Domain.model_validate(raw), levels=("model",)).run(explore_examples=50, races=False, mechanical=0)
    found = [f for f in r.findings if f.kind == "exploration"]
    assert found and any(s.get("action") == "rename_shop" for s in found[0].detail["steps"])
