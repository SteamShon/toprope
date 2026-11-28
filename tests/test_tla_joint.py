"""The joint model in the TLA+ export, and replaying its traces (ADR-0060 §3). TLC itself runs in
the `tla` job; here its output is given as text, as TLC printed it for `examples/two-stores`."""
import os
from pathlib import Path

import pytest

from toprope.decl import Domain, load_domain, load_yaml
from toprope.harness import run_harness
from toprope.tla import export
from toprope.tla.replay import KNOWN, MISMATCH, harness_broken, judge, parse_trace

ROOT = Path(__file__).resolve().parents[1]
TWO = ROOT / "examples/two-stores/two-stores.domain.yaml"
WITHIN = ROOT / "tests/tla/two-stores.within-1.domain.yaml"

STATE_1 = '''State 1: <Initial predicate>
/\\ runs = [place_booking |-> [status |-> "idle", step |-> 0, tries |-> 0, params |-> <<>>]]
/\\ last = <<"init">>
/\\ obj = ( "B-1" :> [ status |-> <<"s", "draft">>, id |-> <<"s", "B-1">>, seat |-> <<"s", "S-1">> ] @@
  "S-1" :> [status |-> <<"s", "free">>, id |-> <<"s", "S-1">>] )
'''
STARTED = '''State 2: <Start_place_booking line 110, col 5 to line 113, col 111 of module Toprope_two_stores>
/\\ last = << "op",
   "place_booking",
   "start",
   "customer",
   <<<<"booking", <<"s", "B-1">>>>, <<"seat", <<"s", "S-1">>>>>> >>
'''


def trace(outcome: str) -> str:
    return ("Error: Invariant Inv_held_seat_is_booked is violated.\nError: The behavior up to this point is:\n"
            + STATE_1 + "\n" + STARTED + "\n"
            + "State 3: <OpStep_place_booking_1 line 115, col 5 to line 127, col 116 of module Toprope_two_stores>\n"
            + f'/\\ last = <<"op", "place_booking", "step", 1, "{outcome}", "hold_seat", "S-1">>\n')


def test_the_joint_export_holds_every_object_and_the_runs():
    e = export(load_domain(TWO))
    assert e.left_out == {}
    assert e.steps == ["Start_place_booking", "OpStep_place_booking_1", "OpStep_place_booking_2", "Resume_place_booking"]
    m = e.module
    assert "VARIABLES obj, last, runs" in m
    assert 'obj = ("S-1" :> ' in m and ' @@ ("B-1" :> ' in m                     # one state, both stores
    assert "Inv_held_seat_is_booked == Settled =>" in m                          # checked when settled
    assert 'Refs(obj, Seq_Booking, "seat", Get(o, "id"))' in m and "OpAny(" in m
    assert "Step_hold_seat_system" not in m and "Do_hold_seat_system(i)" in m   # system acts as a worker only


def test_an_independent_declaration_exports_as_before():
    e = export(load_domain(ROOT / "examples/refunds/refunds.domain.yaml"))
    assert "VARIABLES obj, last\n" in e.module and "runs" not in e.module and e.steps == ["Step_refund_order_support"]


def test_tlcs_trace_of_the_stop_replays_on_the_interpreter_and_is_reproduced():
    d = load_domain(TWO)
    inv, steps = parse_trace(trace("stopped"))
    assert inv == "Inv_held_seat_is_booked"
    assert [(s.kind, s.action, s.outcome) for s in steps] == [("start", "place_booking", None),
                                                              ("step", "hold_seat", "stopped")]
    r = judge(d, inv, steps, harness_broken(d))
    assert r["reproduced"] and r["verdict"] == KNOWN
    explored = run_harness(d, levels=("model",), races=False).exploration["counterexample"]["steps"]
    assert len(explored) == len(steps)                     # both a shortest flow: two moves


def test_a_trace_the_interpreter_does_not_break_is_a_mismatch():
    d = load_domain(TWO)
    inv, steps = parse_trace(trace("written"))            # still running: settled states only are checked
    r = judge(d, inv, steps, set())
    assert r["verdict"] == MISMATCH and not r["reproduced"] and "does not break" in r["why"]


def test_a_move_the_interpreter_cannot_take_is_a_mismatch():
    d = load_domain(TWO)
    inv, steps = parse_trace(trace("stopped").replace('"hold_seat", "S-1"', '"hold_seat", "S-9"'))
    r = judge(d, inv, steps, set())
    assert r["verdict"] == MISMATCH and "is not a move" in r["why"]


def test_within_is_a_counter_in_the_model():
    m = export(load_domain(WITHIN)).module
    assert "VARIABLES obj, last, runs, lag" in m and 'lag = [k \\in {"held-seat-is-booked:S-1"} |-> 0]' in m
    assert 'lag["held-seat-is-booked:" \\o i] < 1' in m and "lag' = NextLag" in m


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
@pytest.mark.parametrize("path", [TWO, WITHIN], ids=["two-stores", "within-1"])
def test_tlc_and_the_explorer_find_the_same_shortest_flow(path, tmp_path):
    from toprope.tla.tlc import model_check
    d = load_domain(path)
    r = model_check(d, Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")
    assert r["broken"] == ["Inv_held_seat_is_booked"] and r["replay"]["reproduced"]
    explored = run_harness(d, levels=("model",), races=False, explore_depth=6).exploration["counterexample"]
    assert len(r["replay"]["steps"]) == len(explored["steps"])


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
def test_the_ci_report_holds_tlcs_verdict_and_its_replay():
    from toprope.harness.ci import ci_report
    r = ci_report(load_domain(TWO), levels=("model",), examples=10, tlc=os.environ["TOPROPE_TLC_JAR"])
    assert r["tlc"]["passes"] and r["tlc"]["replay"]["reproduced"] and r["tlc"]["distinct_states"] == 4
    assert r["exploration"]["mode"] == "joint" and not r["ok"]       # the example's break is a finding
