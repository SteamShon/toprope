"""TLC's "checked" is not a pass when the model leaves out moves that could change what an
invariant reads (ADR-0043). Before, a declaration whose only moves were fan-out operations, which
the model leaves out, was reported as checked and passing, even with its key guard removed."""
import os
from pathlib import Path

import pytest

from toprope.decl import Domain, load_domain
from toprope.tla import export
from toprope.tla.tlc import partial, reads

ROOT = Path(__file__).resolve().parents[1]
RECALL = ROOT / "examples" / "recall" / "recall.domain.yaml"
TWO = ROOT / "examples" / "two-stores" / "two-stores.domain.yaml"


def by_operation():
    """A step that takes an action with approvals, which the model leaves out."""
    raw = load_domain(RECALL).model_dump(by_alias=True, exclude_none=True)
    raw["actions"]["close_recall"]["actor"].append("system")
    raw["operations"]["close_all"] = {"description": "Close it.", "actor": ["quality"], "params": {"recall": {"ref": "Recall"}},
                                      "steps": [{"do": "close_recall", "target": "params.recall"}]}
    return Domain.model_validate(raw)


def test_an_invariant_is_partial_where_a_left_out_move_writes_what_it_reads():
    d = load_domain(RECALL)
    assert reads(d, "Recall", "all(referrers('stocked'), s, s.state == 'pulled')") == {"Recall", "Store"}
    assert partial(d, export(d)) == {}                      # fan-out and approvals are modeled (ADR-0066)
    d = by_operation()
    assert partial(d, export(d)) == {"closed-means-clear": ["operation close_all"]}


def test_a_model_that_leaves_nothing_out_is_whole():
    d = load_domain(TWO)
    assert partial(d, export(d)) == {}


def test_a_link_path_reads_the_linked_object():
    d = load_domain(RECALL)
    assert reads(d, "Store", "target.stocked.state == 'started'") == {"Store", "Recall"}


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
def test_tlc_on_a_model_with_left_out_moves_does_not_pass(tmp_path):
    from toprope.harness.ci import ci_report
    from toprope.tla.tlc import model_check
    r = model_check(by_operation(), Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")
    assert r["verdict"].startswith("checked in part: closed-means-clear can change through operation close_all")
    assert r["partial"]["closed-means-clear"]
    ci = ci_report(by_operation(), levels=("model",), examples=0, tlc=os.environ["TOPROPE_TLC_JAR"])
    assert ci["tlc"]["passes"] is False and not ci["ok"]
