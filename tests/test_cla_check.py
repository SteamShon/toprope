"""The contributor-agreement check (tools/cla_check.py) run on every pull request (ADR-0065)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cla_check", ROOT / "tools/cla_check.py")
cla_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cla_check)


def test_a_signer_passes_and_case_does_not_matter():
    text = "# who signed\nSteamShon  # maintainer\nalice\n"
    assert cla_check.check("steamshon", text) == [] and cla_check.check("Alice", text) == []


def test_anyone_else_is_refused_with_the_fix():
    [e] = cla_check.check("mallory", "SteamShon\n")
    assert "has not signed" in e and "cla-signers.txt" in e and "CONTRIBUTING.md" in e
    assert cla_check.check("mallory", "# mallory\n")            # a comment is not a signature
    assert cla_check.check("", "SteamShon\n")


def test_the_repository_lists_only_the_maintainer_until_the_agreement_is_published():
    listed = cla_check.signers((ROOT / ".github/cla-signers.txt").read_text())
    assert listed == {"steamshon"}


def test_cli_exit_codes(tmp_path):
    f = tmp_path / "signers.txt"
    f.write_text("SteamShon\n")
    assert cla_check.main(["--author", "SteamShon", "--signers", str(f)]) == 0
    assert cla_check.main(["--author", "mallory", "--signers", str(f)]) == 1
