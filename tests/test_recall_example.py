"""The recall example (ADR-0066): quality and legal each sign off before a recall starts, the lot is
pulled from every store that stocked it, and two quality leads close it."""
from pathlib import Path

from toprope.decl import load_domain, validate_domain
from toprope.exec import Execution
from toprope.harness import Harness
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.types import Actor
from toprope.store import MemoryEventStore

RECALL = Path(__file__).resolve().parents[1] / "examples" / "recall" / "recall.domain.yaml"
PEOPLE = {"qa": Actor("ana", "person", ("quality",)), "qb": Actor("ben", "person", ("quality",)),
          "lg": Actor("lee", "person", ("legal",))}


def execution() -> Execution:
    ex = Execution(load_domain(RECALL), MemoryEventStore(), StaticIdentity({k: Caller(a) for k, a in PEOPLE.items()}))
    ex.seed_world()
    return ex


def test_the_example_is_valid_and_its_harness_passes():
    # Before the harness copied the objects that point at a case's instance, `every-shelf-clear`
    # was planned from the world's stores but run on a copy no store pointed at.
    d = load_domain(RECALL)
    assert validate_domain(d) == []
    r = Harness(d, levels=("model", "execution")).run(explore_examples=50, races=False, mechanical=0)
    assert r.ok, [(f.kind, f.case) for f in r.findings]


def test_a_recall_starts_once_quality_and_legal_sign_off_and_comes_off_every_shelf():
    ex = execution()
    why = {"reason": "contaminated"}
    assert ex.submit("qa", "start_recall", "R-1", why, "k1").status == "pending"
    assert ex.state("R-1")["state"] == "draft"
    assert ex.submit("qb", "start_recall", "R-1", why, "k2").code == "approvals"     # quality already counted
    assert ex.submit("lg", "start_recall", "R-1", why, "k3").ok
    out = ex.run_operation("qa", "pull_from_shelves", {"recall": "R-2"}, "run-1")
    assert [(o.get("item"), o["status"]) for o in out] == [("S-2", "ok"), ("S-3", "ok")]
    assert ex.submit("qa", "close_recall", "R-2", {}, "k4").status == "pending"
    assert ex.submit("qb", "close_recall", "R-2", {}, "k5").ok
    assert ex.state("R-2")["state"] == "closed"


def test_a_recall_does_not_close_while_a_shelf_still_holds_the_lot():
    ex = execution()
    assert ex.submit("qa", "close_recall", "R-2", {}, "k1").code == "every-shelf-clear"
