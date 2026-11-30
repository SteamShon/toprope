"""An ontology platform's full metadata (the OSDK shape) to a proposed draft (ADR-0064 §3.3)."""
import copy
import json
from pathlib import Path

import pytest

from toprope.decl import Domain
from toprope.importers import Profile, import_source

EX = Path(__file__).resolve().parents[1] / "examples/import/bike-rental.ontology.json"


def draft_of(tmp_path=None, doc=None, profile=None):
    path = EX
    if doc is not None:
        path = tmp_path / "o.json"
        path.write_text(json.dumps(doc))
    return import_source("osdk", str(path), domain="rental", profile=profile)


def test_objects_links_and_actions_become_a_draft_that_validates():
    out = draft_of()
    d = out["draft"]
    Domain.model_validate(d)
    assert list(d["objects"]) == ["Bike", "Rental"]
    assert set(d["objects"]["Rental"]["properties"]) == {"days", "plan", "started_at"}      # no id, no foreign key
    assert d["objects"]["Rental"]["properties"]["days"]["optional"] is False                # NOT_NULLABLE
    assert d["links"] == {"bike": {**d["links"]["bike"], "from": "Rental", "to": "Bike", "cardinality": "many-to-one"}}
    start = d["actions"]["start_rental"]
    assert start["creates"] == "Rental" and start["params"]["bike"]["ref"] == "Bike"
    assert start["params"]["plan"]["enum"] == ["basic", "plus"]
    assert start["preconditions"][0]["check"] == "params.days >= 1 and params.days <= 30"
    assert start["effects"] == [{"set": {"target.days": "params.days", "target.plan": "params.plan"}},
                                {"set": {"target.bike": "params.bike"}}]
    retire = d["actions"]["retire_bike"]
    assert retire["target"] == "Bike" and retire["params"] == {} and retire["effects"] == [{"set": {"target.status": "'retired'"}}]
    assert "purge_rental" not in d["actions"] and all(e["status"] == "proposed" for e in d["actions"].values())


def test_what_the_metadata_does_not_carry_becomes_questions():
    qs = "\n".join(draft_of()["questions"])
    for said in ("What must hold before start_rental", "What must hold before retire_bike",   # submission criteria
                 "Which property of a Bike is its stage", "Bike.photo is an attachment value",
                 "sets startedAt from a currentTime value", "purgeRental has a deleteObject rule",
                 "Which object does purge_rental act on", "also has interfaceTypes", "Who may start a rental"):
        assert said in qs, said


def test_a_field_it_does_not_know_is_refused_by_name_or_asked(tmp_path):
    doc = json.loads(EX.read_text())
    doc["objectTypes"]["Bike"]["objectType"]["lifecycle"] = "x"
    doc["newTopLevel"] = {}
    with pytest.raises(ValueError, match=r"/newTopLevel, /objectTypes/Bike/objectType/lifecycle"):
        draft_of(tmp_path, doc)
    out = draft_of(tmp_path, doc, Profile(options={"unknown_fields": "ask"}))
    assert any("/objectTypes/Bike/objectType/lifecycle is a field this importer does not know" in q
               for q in out["questions"])


def test_summary_metadata_names_the_object_and_asks_for_the_fields(tmp_path):
    doc = copy.deepcopy(json.loads(EX.read_text()))
    doc.pop("actionTypesFullMetadata")
    out = draft_of(tmp_path, doc)
    a = out["draft"]["actions"]["retire_bike"]
    assert a["target"] == "Bike" and "effects" not in a
    assert any("Which fields does retire_bike set" in q for q in out["questions"])


def test_it_is_verified_as_a_draft(tmp_path):
    from toprope.verify.cli import main
    rep = tmp_path / "r.json"
    with pytest.raises(SystemExit):
        main([str(EX), "--from", "osdk", "--domain", "rental", "--levels", "model", "--json", str(rep)])
    r = json.loads(rep.read_text())
    assert r["ontology"]["source"]["kind"] == "osdk" and "actions.start_rental" in r["proposed"]
    assert r["ontology"]["source"]["questions"] >= 9
