"""LinkML and SHACL in, LinkML out: the semantic half, and what each side cannot hold (ADR-0064 §3.4–3.5)."""
from pathlib import Path

import pytest
import yaml

from toprope.decl import Domain, load_domain
from toprope.exporters import exporter
from toprope.exporters.cli import main as export_main
from toprope.importers import import_source

EX = Path(__file__).resolve().parents[1] / "examples"
LINKML, SHACL = EX / "import/greenhouse.linkml.yaml", EX / "import/greenhouse.shacl.ttl"


def semantic(d):
    """Things with their facts, links and invariants, without provenance."""
    strip = lambda v: {k: x for k, x in v.items() if k not in ("source", "status", "description")}  # noqa: E731
    return ({o: {p: dict(s) for p, s in v["properties"].items()} for o, v in d["objects"].items()},
            {n: strip(v) for n, v in (d.get("links") or {}).items()},
            sorted((i["on"], i["check"]) for i in d.get("invariants") or []))


def test_linkml_becomes_things_facts_links_bounds_and_stages():
    out = import_source("linkml", str(LINKML), domain="greenhouse")
    d = out["draft"]
    Domain.model_validate(d)
    objects, links, invs = semantic(d)
    assert set(objects) == {"Bed", "Planting"}                                  # the abstract parent is not a thing
    assert objects["Bed"] == {"label": {"type": "string", "optional": True}, "capacity": {"type": "integer", "optional": False}}
    assert objects["Planting"]["crop"] == {"enum": ["lettuce", "basil", "tomato"], "optional": False}
    assert "id" not in objects["Planting"] and "notes" not in objects["Planting"]
    assert links == {"bed": {"from": "Planting", "to": "Bed", "cardinality": "many-to-one", "required": True}}
    assert invs == [("Bed", "target.capacity == null or target.capacity <= 40"),
                    ("Bed", "target.capacity == null or target.capacity >= 1"),
                    ("Planting", "target.seedlings == null or target.seedlings >= 0")]
    assert list(d["transitions"]["Planting"]["matrix"]) == ["sown", "growing", "harvested"]
    qs = "\n".join(out["questions"])
    for said in ("Bed inherits from NamedThing", "Planting.notes is a list", "Planting.sown_on has `pattern`",
                 "Planting has a rule", "Which actions create a Planting"):
        assert said in qs, said


def test_shacl_says_the_same_where_it_says_it():
    out = import_source("shacl", str(SHACL), domain="greenhouse")
    d = out["draft"]
    Domain.model_validate(d)
    lo, ll, li = semantic(import_source("linkml", str(LINKML), domain="greenhouse")["draft"])
    so, sl, si = semantic(d)
    assert so["Bed"] == lo["Bed"] and sl == ll and si == li
    assert so["Planting"]["stage"] == lo["Planting"]["stage"]
    qs = "\n".join(out["questions"])
    assert "sownOn has sh:pattern" in qs and "neighbours may point at many Planting" in qs


def test_bad_turtle_names_its_fix(tmp_path):
    f = tmp_path / "bad.ttl"
    f.write_text("this is not turtle ][")
    with pytest.raises(ValueError, match="is not RDF this importer can read"):
        import_source("shacl", str(f), domain="x")


def test_the_linkml_export_round_trips_the_semantic_half(tmp_path):
    d = Domain.model_validate(import_source("linkml", str(LINKML), domain="greenhouse")["draft"])
    out = exporter("linkml").export(d)
    f = tmp_path / "back.linkml.yaml"
    f.write_text(out.text)
    again = import_source("linkml", str(f), domain="greenhouse")["draft"]
    assert semantic(again) == semantic(d.model_dump(mode="json", by_alias=True, exclude_none=True))
    assert any("transition matrix of Planting" in x for x in out.lost)


def test_what_linkml_cannot_hold_is_said(capsys):
    export_main(["linkml", str(EX / "two-stores/two-stores.domain.yaml")])
    io = capsys.readouterr()
    schema = yaml.safe_load(io.out)
    assert set(schema["classes"]) == {"Seat", "Booking"} and schema["classes"]["Booking"]["attributes"]["seat"]["range"] == "Seat"
    for said in ("lost: invariant held-seat-is-booked (cross)", "lost: 2 action(s)", "lost: the transition matrix of Seat",
                 "lost: 1 operation(s): place_booking"):
        assert said in io.err, said
    export_main(["--list"])
    assert "linkml" in capsys.readouterr().out
