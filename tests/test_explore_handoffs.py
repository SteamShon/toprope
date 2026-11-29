"""A composition's members explored together, with their handoffs late and in any order
(ADR-0061 §3)."""
import shutil
from pathlib import Path

import pytest
import yaml

from toprope.compose import load_composition
from toprope.decl import load_yaml
from toprope.harness.cli import main as harness_cli
from toprope.harness.handoffs import explore_handoffs, story

EX = Path(__file__).resolve().parent.parent / "examples/shop-shipping"
COMP = EX / "shop-shipping.composition.yaml"


def moves(e):
    return [(s["member"], s["action"], s["target"], s["outcome"]) for s in e["counterexample"]["steps"]]


def copy(tmp_path, shop=None, shipping=None, comp=None):
    for name, change in (("shop.domain.yaml", shop), ("shipping.domain.yaml", shipping),
                         ("shop-shipping.composition.yaml", comp)):
        raw = load_yaml((EX / name).read_text())
        if change:
            change(raw)
        (tmp_path / name).write_text(yaml.safe_dump(raw, sort_keys=False))
    return load_composition(tmp_path / "shop-shipping.composition.yaml")


def ship_only(tmp_path, **kw):
    def shop(r):
        del r["handoffs"]["stop_it"]

    def comp(r):
        r["wiring"] = [w for w in r["wiring"] if w["from"] != "shop.stop_it"]
    return copy(tmp_path, shop=shop, comp=comp, **kw)


def test_a_cancel_that_overtakes_its_create_is_refused_as_a_shortest_flow():
    e = explore_handoffs(load_composition(COMP))
    assert e["mode"] == "composed" and e["counterexample"]["kind"] == "handoff-refused"
    assert e["counterexample"]["handoff"] == "shop.stop_it"
    assert moves(e) == [("shop", "place_order", "O-1", "ok"), ("shop", "cancel_order", "O-1", "ok"),
                        ("shipping", "cancel_shipment", "SH-O-1", "not-found")]


def test_handoffs_delivered_in_order_break_nothing(tmp_path):
    e = explore_handoffs(ship_only(tmp_path))
    assert e["counterexample"] is None and e["complete"] and e["states"] == 5


def test_a_receivers_invariant_broken_by_a_handoff_is_found(tmp_path):
    def shipping(r):
        r["invariants"] = [{"id": "not-o1", "on": "Shipment", "scope": "cross", "check": "target.order != 'O-1'",
                            "reason": "O-1 is never shipped."}]
    e = explore_handoffs(ship_only(tmp_path, shipping=shipping))
    assert e["counterexample"]["kind"] == "invariant" and e["counterexample"]["member"] == "shipping"
    assert moves(e) == [("shop", "place_order", "O-1", "ok"), ("shipping", "request_shipment", "SH-O-1", "delivered")]


def test_the_story_says_which_work_was_not_done():
    c = load_composition(COMP)
    text = story(c, explore_handoffs(c)["counterexample"])
    assert "handoff stop_it reaches shipping" in text and "was not done in shipping" in text


def test_the_cli_fails_on_a_refused_handoff_and_passes_without_it(tmp_path, capsys):
    with pytest.raises(SystemExit) as e:
        harness_cli(["--composition", str(COMP), "--levels", "model", "--examples", "5", "--explore-handoffs"])
    assert e.value.code == 1 and "[handoff-refused]" in capsys.readouterr().out
    ship_only(tmp_path)
    with pytest.raises(SystemExit) as e:
        harness_cli(["--composition", str(tmp_path / "shop-shipping.composition.yaml"), "--levels", "model",
                     "--examples", "5", "--explore-handoffs"])
    assert e.value.code == 0 and "handoffs explored: 5 states" in capsys.readouterr().out
