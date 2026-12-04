"""A world TLC cannot hold (a non-integer number in a fixture) is reported as not checked, with
the exporter's gap, instead of stopping the run with a traceback (found on a declaration whose
fixtures held scores such as 0.8)."""
import os
from pathlib import Path

import pytest
import yaml

from toprope.decl import Domain, load_domain
from toprope.harness.cli import main as harness
from toprope.tla import Unsupported, export
from toprope.tla.tlc import PASSING, model_check

REFUNDS = Path(__file__).resolve().parents[1] / "examples" / "refunds" / "refunds.domain.yaml"


def with_a_fraction(tmp_path) -> Path:
    raw = load_domain(REFUNDS).model_dump(mode="json", by_alias=True, exclude_none=True)
    fx = raw["world"]["fixtures"]
    obj, data = next((o, x) for f in fx for o, x in f.items()
                     if any(isinstance(v, (int, float)) and not isinstance(v, bool) for v in x.values()))
    key = next(k for k, v in data.items() if isinstance(v, (int, float)) and not isinstance(v, bool))
    data[key] = 2.5
    p = tmp_path / "frac.domain.yaml"
    p.write_text(yaml.safe_dump(raw, sort_keys=False))
    Domain.model_validate(raw)
    return p


def test_the_export_names_the_world_object_it_cannot_hold(tmp_path):
    d = load_domain(with_a_fraction(tmp_path))
    with pytest.raises(Unsupported, match=r"the world's \w+ \S+: the non-integer number 2.5") as e:
        export(d)
    assert e.value.gap == "non-integer-number"


def test_model_check_reports_not_checked_and_does_not_pass(tmp_path):
    d = load_domain(with_a_fraction(tmp_path))
    r = model_check(d, tmp_path / "no-jar-needed.jar", tmp_path, "t")    # stops before TLC runs
    assert r["verdict"].startswith("not checked: the model cannot hold the world's")
    assert "Fix: give the world's objects values TLC can hold" in r["verdict"]
    assert r["judged"] not in PASSING and r["gap"] == "non-integer-number"


def test_writing_the_module_says_what_it_cannot_hold(tmp_path, capsys):
    with pytest.raises(SystemExit) as e:
        harness(["--domain", str(with_a_fraction(tmp_path)), "--tla", str(tmp_path / "out")])
    assert e.value.code == 1 and "the non-integer number 2.5" in capsys.readouterr().err


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
def test_the_ci_report_fails_instead_of_stopping(tmp_path):
    from toprope.harness.ci import ci_report
    ci = ci_report(load_domain(with_a_fraction(tmp_path)), levels=("model",), examples=0,
                   tlc=os.environ["TOPROPE_TLC_JAR"])
    assert ci["tlc"]["passes"] is False and not ci["ok"] and "not checked" in ci["summary"]
