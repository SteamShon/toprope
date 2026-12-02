"""TLC's "checked" is not a pass when the model leaves out moves that could change what an
invariant reads (ADR-0043). Before, a declaration whose only moves were fan-out operations, which
the model leaves out, was reported as checked and passing, even with its key guard removed."""
import os
from pathlib import Path

import pytest

from toprope.decl import load_domain
from toprope.tla import export
from toprope.tla.tlc import partial, reads

ROOT = Path(__file__).resolve().parents[1]
RECALL = ROOT / "examples" / "recall" / "recall.domain.yaml"
TWO = ROOT / "examples" / "two-stores" / "two-stores.domain.yaml"


def test_an_invariant_is_partial_where_a_left_out_move_writes_what_it_reads():
    d = load_domain(RECALL)
    assert reads(d, "Recall", "all(referrers('stocked'), s, s.state == 'pulled')") == {"Recall", "Store"}
    # The fan-out operation is modeled (ADR-0066 §3); the approval actions are not yet.
    assert partial(d, export(d)) == {"closed-means-clear": ["close_recall", "start_recall"]}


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
    r = model_check(load_domain(RECALL), Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")
    assert r["verdict"].startswith("checked in part: closed-means-clear can change through close_recall, start_recall")
    assert r["partial"]["closed-means-clear"]
    ci = ci_report(load_domain(RECALL), levels=("model",), examples=0, tlc=os.environ["TOPROPE_TLC_JAR"])
    assert ci["tlc"]["passes"] is False and not ci["ok"]
