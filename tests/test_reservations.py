"""Reservations: a guard over other objects, isolated by a stream of its own (ADR-0062 §2)."""
import threading
from pathlib import Path

import pytest

from toprope.decl import Domain, load_domain, load_yaml
from toprope.harness import run_harness
from toprope.semantics.model import ReferenceModel
from toprope.semantics.types import Actor, Command
from toprope.store import ConcurrencyError, MemoryEventStore
from toprope.store.sqlite import SQLiteEventStore

LIB = Path(__file__).resolve().parents[1] / "examples/library/library.domain.yaml"
LIBRARIAN = Actor("lib", "person", ("librarian",))


def model(d=None, store=None):
    return ReferenceModel(d or load_domain(LIB), store or MemoryEventStore())


def do(m, action, target, key):
    o = m.execute(Command(LIBRARIAN, action, target, {}, key))
    return o.status, o.code


def test_one_copy_is_lent_once_at_a_time():
    m = model()
    assert do(m, "start_loan", "L-1", "a") == ("ok", None)
    assert do(m, "start_loan", "L-2", "b") == ("denied", "reservation")
    assert do(m, "return_loan", "L-1", "c") == ("ok", None)
    assert do(m, "start_loan", "L-2", "d") == ("ok", None)                 # the claim was released
    assert m.reservation("on-loan", "B-1")[1] == {"L-2"}


def test_a_book_on_loan_is_not_withdrawn_and_a_loaded_loan_holds_its_claim():
    m = model()
    assert do(m, "withdraw_book", "B-2", "a") == ("denied", "reservation")   # L-3 was loaded active
    assert "held by 1 Loan(s) in active (L-3)" in m.store.read_attempts("B-2")[-1].payload["reason"]
    assert do(m, "start_loan", "L-1", "b") == ("ok", None)
    assert do(m, "withdraw_book", "B-1", "c") == ("denied", "reservation")
    assert do(m, "return_loan", "L-1", "d") == ("ok", None)
    assert do(m, "withdraw_book", "B-1", "e") == ("ok", None)


def test_a_withdrawn_book_is_closed_to_new_claims():
    raw = load_yaml(LIB.read_text())
    raw["actions"]["start_loan"]["preconditions"] = []                      # only the reservation guards it
    m = model(Domain.model_validate(raw))
    assert do(m, "withdraw_book", "B-1", "a") == ("ok", None)
    assert do(m, "start_loan", "L-1", "b") == ("denied", "reservation")
    assert m.reservation("on-loan", "B-1")[2] is True


def test_a_claim_is_undone_when_the_objects_own_append_loses():
    m = model()
    real, lost = m.store.append, []

    def once(stream, v, events):
        if stream == "L-1" and not lost:
            lost.append(stream)
            raise ConcurrencyError("someone else moved L-1")
        return real(stream, v, events)
    m.store.append = once
    assert do(m, "start_loan", "L-1", "a") == ("ok", None)                 # retried, and then it held
    kinds = [e.type for e in m.store.read("reservation:on-loan:B-1")]
    assert kinds == ["Claimed", "Released", "Claimed"] and m.reservation("on-loan", "B-1")[1] == {"L-1"}


@pytest.mark.parametrize("first,second", [("start_loan:L-1", "withdraw_book:B-1"),
                                          ("start_loan:L-1", "start_loan:L-2")])
def test_two_commands_at_once_on_one_key_never_both_pass(tmp_path, first, second):
    d = load_domain(LIB)
    for n in range(12):
        db = str(tmp_path / f"r{n}.db")
        ReferenceModel(d, SQLiteEventStore(db))                               # seeds the fixtures once
        got = [None, None]
        gate = threading.Barrier(2)

        def go(i, spec):
            m = ReferenceModel(d, SQLiteEventStore(db), seed_world=False)    # each its own connection: a real race
            action, target = spec.split(":")
            gate.wait()
            got[i] = do(m, action, target, f"k{i}")
        ts = [threading.Thread(target=go, args=(i, s)) for i, s in enumerate((first, second))]
        for t in ts:
            t.start()
        for t in ts:
            t.join(30)
        assert sorted(s for s, _ in got) == ["denied", "ok"], got
        m = ReferenceModel(d, SQLiteEventStore(db), seed_world=False)
        loans = [st for _, st in m.scan("Loan") if st["status"] == "active" and st["book"] == "B-1"]
        assert len(loans) <= 1 and not (loans and m.state("B-1")["status"] == "withdrawn")


def test_the_harness_and_the_explorer_pass_on_the_library():
    r = run_harness(load_domain(LIB), levels=("model", "execution"), races=False)
    assert r.ok, r.summary()
    assert r.exploration["mode"] == "joint" and r.exploration["counterexample"] is None


def test_a_store_lists_streams_by_type_and_fills_its_index_once(tmp_path):
    db = str(tmp_path / "s.db")
    m = ReferenceModel(load_domain(LIB), SQLiteEventStore(db))
    assert m.store.streams_of("Loan") == ["L-1", "L-2", "L-3"] and m.store.streams_of("Book") == ["B-1", "B-2"]
    m.store._db.execute("DELETE FROM aggregates")                           # a store written before the index
    assert SQLiteEventStore(db).streams_of("Loan") == ["L-1", "L-2", "L-3"]
    assert [oid for oid, _ in m.scan("Loan")] == ["L-1", "L-2", "L-3"]
    assert "reservation:on-loan:B-2" not in m.store.streams_of("Loan")


def test_the_joint_tla_export_guards_moves_with_the_reservation():
    from toprope.tla import export
    e = export(load_domain(LIB))
    assert "Holders_on_loan(k) ==" in e.module and 'Holders_on_loan(Get(o, "id")) = {}' in e.module
    assert "Cardinality(Holders_on_loan(Key_on_loan(o)) \\ {i}) < 1" in e.module
    assert e.left_out == {"reservation on-loan": "its claims and blocks are modeled; a key closed by a blocks "
                                                 "action is not"}


@pytest.mark.skipif(not __import__("os").environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
def test_tlc_checks_the_library_and_finds_the_break_without_its_reservation(tmp_path):
    import os
    from toprope.tla.tlc import model_check
    jar = Path(os.environ["TOPROPE_TLC_JAR"])
    assert model_check(load_domain(LIB), jar, tmp_path, "a")["verdict"] == "checked"
    broken = model_check(load_domain(LIB.parents[2] / "tests/tla/library.no-reservation.domain.yaml"), jar, tmp_path, "b")
    assert broken["broken"] == ["Inv_no_loan_on_a_withdrawn_book"] and broken["replay"]["reproduced"]
