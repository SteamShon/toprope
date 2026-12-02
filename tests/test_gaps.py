"""Gap signals, written where Toprope runs (ADR-0063 §1)."""
import copy
import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from toprope import gaps
from toprope.decl import Domain, load_domain, load_yaml
from toprope.errors import catalog, gaps_marked

ROOT = Path(__file__).resolve().parent.parent
TWO = ROOT / "examples/two-stores/two-stores.domain.yaml"


@pytest.fixture
def log(tmp_path, monkeypatch):
    f = tmp_path / "gaps.jsonl"
    monkeypatch.setenv(gaps.ENV, str(f))
    gaps._forget()
    return f


def signals(f):
    return [(e["kind"], e["coord"]) for e in gaps.read(f)]


def test_the_log_is_in_the_nearest_folder_that_uses_toprope(tmp_path, monkeypatch):
    monkeypatch.delenv(gaps.ENV)
    (tmp_path / "repo/.toprope").mkdir(parents=True)
    (tmp_path / "repo/sub/deeper").mkdir(parents=True)
    (tmp_path / "elsewhere").mkdir()
    assert gaps.log_path(tmp_path / "repo/sub/deeper") == (tmp_path / "repo/.toprope/gaps.jsonl").resolve()
    assert gaps.log_path(tmp_path / "elsewhere") is None
    monkeypatch.setenv(gaps.ENV, "off")
    assert gaps.log_path(tmp_path / "repo") is None


def test_a_signal_is_written_once_per_process_and_bad_lines_are_skipped(log):
    assert gaps.record("not-built", "schema:x") is not None
    assert gaps.record("not-built", "schema:x") is None
    with open(log, "a") as f:
        f.write("not json\n" + json.dumps({"kind": "nonsense", "coord": "y"}) + "\n")
    assert signals(log) == [("not-built", "schema:x")]
    with pytest.raises(ValueError, match="unknown gap kind"):
        gaps.record("telemetry", "z")


def test_a_construct_not_built_yet_writes_its_schema_path(log):
    r = load_yaml(TWO.read_text())
    r["actions"]["hold_seat"]["actor"] = ["external:billing"]   # approvals, the example before, are built (ADR-0066)
    with pytest.raises(ValidationError, match="not implemented until M0b"):
        Domain.model_validate(r)
    assert signals(log) == [("not-built", "schema:actions.actor.external")]


def test_an_error_marked_as_a_gap_writes_its_id_when_raised_only(log, tmp_path):
    from toprope.proxy import StoreLock
    StoreLock(f"sqlite:{tmp_path / 'ok.db'}")                     # built, not raised: nothing
    assert signals(log) == []
    with pytest.raises(SystemExit, match="shared lock M0b brings"):
        StoreLock("sqlite::memory:")
    assert signals(log) == [("gap-error", "error:proxy-shared-store-lock")]


def test_what_the_exporter_has_not_built_is_a_signal_and_what_the_world_lacks_is_not(log):
    from toprope.tla import export
    r = load_yaml(TWO.read_text())
    plain = copy.deepcopy(r)
    plain["world"]["fixtures"] = [f for f in plain["world"]["fixtures"] if "Booking" not in f]
    e = export(Domain.model_validate(plain))
    assert e.left_out and signals(log) == []                       # no fixture: the world's, not a gap
    r["invariants"][0]["check"] = "target.status != 'held' or 1.5 > 1"
    e = export(Domain.model_validate(r))
    assert any("non-integer" in v for v in e.left_out.values())
    assert signals(log) == [("left-out", "tla:non-integer-number")]
    assert gaps.read(log)[0]["where"] == "invariant held-seat-is-booked"     # the element, kept local


def test_an_explorer_that_hits_its_bound_is_a_signal(log):
    from toprope.harness.joint import Joint
    from toprope.harness.run import Harness
    r = load_yaml(TWO.read_text())
    r["invariants"][0]["check"] = "target.status != 'held' or count(referrers('seat')) > 0"
    st = Joint(Harness(Domain.model_validate(r), levels=("model",))).explore(depth=6, max_states=2)
    assert not st["complete"] and signals(log) == [("left-out", "explore:max-states")]


def test_gap_marks_are_literal_ids_inside_functions_and_listed_in_the_catalog():
    marks = gaps_marked()
    assert {m[2] for m in marks} >= {"proxy-shared-store-lock", "deploy-migration-plan"}
    for mod, line, gid, inside in marks:
        assert gid is not None and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", gid), f"{mod}:{line}: give `gap=` a kebab-case literal"
        assert inside, f"{mod}:{line}: a gap mark in a module-level constant would write a signal at import"
    text = catalog()
    assert "## Framework gaps" in text and "`proxy-shared-store-lock`" in text and "(gap `deploy-migration-plan`)" in text
