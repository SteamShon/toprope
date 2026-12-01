"""Reactions and timers in the joint TLA+ export, and replaying them (ADR-0061 §2). TLC itself
runs in the `tla` job; here its output is given as text, as TLC printed it."""
import os
from pathlib import Path

import pytest

from toprope.decl import Domain, load_domain, load_yaml
from toprope.harness import run_harness
from toprope.tla import export
from toprope.tla.replay import KNOWN, MISMATCH, harness_broken, judge, parse_trace

ROOT = Path(__file__).resolve().parent
VIEW = ROOT / "joint/late-view.domain.yaml"
TWO = ROOT / "joint/late-view.two-views.domain.yaml"
TIMER = ROOT / "joint/late-view.timer.domain.yaml"
WITHIN = ROOT / "joint/late-view.within-1.domain.yaml"


def trace(delivered: str) -> str:
    return ('Error: Invariant Inv_view_is_current is violated.\nError: The behavior up to this point is:\n'
            'State 1: <Initial predicate>\n/\\ last = <<"init">>\n\n'
            'State 2: <Step_hold_seat_clerk line 109, col 25 to line 114, col 34 of module Toprope_late_view>\n'
            '/\\ last = <<"hold_seat", "clerk", "S-1", <<>>>>\n\n'
            'State 3: <Deliver_refresh line 148, col 20 to line 153, col 21 of module Toprope_late_view>\n'
            f'/\\ last = <<"reaction", "refresh", "V-1", "{delivered}">>\n')


def test_the_joint_export_queues_reactions_and_fires_timers():
    e = export(load_domain(VIEW))
    assert e.left_out == {}                                         # refresh_view too: no matrix, joint
    assert e.steps == ["Step_hold_seat_clerk", "Step_free_seat_clerk", "Deliver_refresh", "Fire_release_held"]
    m = e.module
    assert "VARIABLES obj, last, pending, fired" in m and "pending = {}" in m and "fired = {}" in m
    assert "When_refresh(F, o, p) == Pass(OpNe(Attr(R(o), \"status\"), Attr(R(p), \"status\")))" in m
    assert "pending' = pending \\cup Trig(obj, obj')" in m and "fired' = Rearm(obj', fired)" in m
    assert 'CASE t = "release-held" -> Get(r, "status") = S("held")' in m


def test_an_action_on_an_object_with_no_matrix_is_left_out_of_an_independent_model():
    raw = load_yaml(VIEW.read_text())
    raw["invariants"] = []                                          # no cross invariant: not joint
    assert export(Domain.model_validate(raw)).left_out == {"refresh_view": "SeatView has no matrix"}


def test_tlcs_trace_with_a_late_delivery_replays_and_is_reproduced():
    d = load_domain(TWO)
    inv, steps = parse_trace(trace("delivered"))
    assert [(s.kind, s.op, s.target, s.outcome) for s in steps] == [
        ("action", None, "S-1", None), ("reaction", "refresh", "V-1", "delivered")]
    r = judge(d, inv, steps, harness_broken(d))
    assert r["reproduced"] and r["verdict"] == KNOWN
    explored = run_harness(d, levels=("model",), races=False).exploration["counterexample"]["steps"]
    assert len(explored) == len(steps)


def test_a_delivery_the_interpreter_would_not_make_is_a_mismatch():
    d = load_domain(TWO)
    inv, steps = parse_trace(trace("refused"))                     # the interpreter admits it
    assert judge(d, inv, steps, set())["verdict"] == MISMATCH


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
@pytest.mark.parametrize("path", [VIEW, TWO, TIMER], ids=["late-view", "two-views", "timer"])
def test_tlc_and_the_explorer_find_the_same_shortest_flow(path, tmp_path):
    from toprope.tla.tlc import model_check
    d = load_domain(path)
    r = model_check(d, Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")
    assert r["broken"] == ["Inv_view_is_current"] and r["replay"]["reproduced"]
    explored = run_harness(d, levels=("model",), races=False).exploration["counterexample"]
    assert len(r["replay"]["steps"]) == len(explored["steps"])


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
def test_tlc_and_the_explorer_agree_that_one_late_delivery_is_tolerated(tmp_path):
    from toprope.tla.tlc import model_check
    d = load_domain(WITHIN)
    assert model_check(d, Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")["verdict"] == "checked"
    assert run_harness(d, levels=("model",), races=False).exploration["counterexample"] is None
