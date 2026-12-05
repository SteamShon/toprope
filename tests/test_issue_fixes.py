"""Every issue the declaration check reports names its fix (ADR-0049, ADR-0053 §5).

The scan in `test_error_fixes.py` reads raised errors and refusals; a declaration issue is neither,
so each issue code carries its fix in `toprope.decl.fixes`.
"""
import re
from pathlib import Path

import yaml

from toprope.decl import Domain, validate_domain
from toprope.decl.fixes import ISSUE_FIXES
from toprope.decl.validate import Issue
from toprope.errors import MARK

ROOT = Path(__file__).resolve().parents[1]
REFUNDS = ROOT / "examples/refunds/refunds.domain.yaml"
CODE = re.compile(r'Issue\(\s*"([a-z-]+)"')


def test_every_issue_code_written_in_the_package_has_a_fix():
    used = {m for p in (ROOT / "src/toprope").rglob("*.py") for m in CODE.findall(p.read_text())}
    missing = sorted(used - set(ISSUE_FIXES))
    assert not missing, "issue codes without a fix; add them to toprope/decl/fixes.py: " + ", ".join(missing)


def test_an_issue_shows_its_fix_once_even_when_passed_on():
    i = Issue("unknown-object", "links.l", "unknown object 'Ordr'")
    assert i.message.count(MARK) == 1
    assert Issue(i.code, f"members.m.{i.where}", i.message).message == i.message


def _refunds_with(effect: dict) -> Domain:
    raw = yaml.safe_load(REFUNDS.read_text())
    raw["objects"]["Order"]["properties"]["refund_kind"] = {"enum": ["mistake", "fraud"]}
    raw["actions"]["refund_order"]["effects"] = [{"set": effect}]
    return Domain.model_validate(raw)


def test_a_bare_enum_value_says_yaml_dropped_its_quotes():
    # Written in YAML as `{target.refund_kind: 'mistake'}`: YAML reads the quotes as its own.
    issues = [i for i in validate_domain(_refunds_with({"target.refund_kind": "mistake"}))
              if i.code == "unknown-root"]
    assert len(issues) == 1
    assert "\"'mistake'\"" in issues[0].message
    assert "Order.refund_kind" in issues[0].message


def test_a_quoted_enum_value_is_fine():
    assert not validate_domain(_refunds_with({"target.refund_kind": "'mistake'"}))
