"""Work around the gate, and a Toprope with changes of one's own (ADR-0063 §1)."""
import base64
import hashlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from toprope import gaps
from toprope.gaps.patch import local_patches
from test_proxy_unknown import Gate, payments  # noqa: F401  (the fixture)


@pytest.fixture
def log(tmp_path, monkeypatch):
    f = tmp_path / "gaps.jsonl"
    monkeypatch.setenv(gaps.ENV, str(f))
    gaps._forget()
    return f


def signals(f):
    return [(e["kind"], e["coord"], e["where"]) for e in gaps.read(f)]


def test_drift_and_an_outcome_a_person_had_to_decide_are_work_around_the_gate(payments, tmp_path, log):  # noqa: F811
    from toprope.proxy import _drift_event, resolve_unknown_by_person, unknown_effects
    g = Gate(payments, tmp_path, read_back=None)
    _drift_event(g.ex, "O-8", "Order", "DriftObserved", {"gate": "paid", "server": "refunded", "field": "status"})
    g.call("refund_order", {"order_id": "O-3", "amount": 5})          # no answer: unknown, no read_back
    [eid] = unknown_effects(g.ex, "O-3")
    resolve_unknown_by_person(g.ex, eid, False, g.ids.resolve("t-dana"))
    assert signals(log) == [("around-gate", "proxy:drift", "Order"),
                            ("around-gate", "proxy:unknown-without-read-back", "mcp:refund_order")]


def _hash(b: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(b).digest()).rstrip(b"=").decode()


def fake_dist(root: Path, files: dict[str, bytes], direct=None):
    class F(str):
        pass
    out = []
    for rel, recorded in files.items():
        f = F(rel)
        f.hash = SimpleNamespace(mode="sha256", value=_hash(recorded))
        out.append(f)
    return SimpleNamespace(files=out, locate_file=lambda f: root / f,
                           read_text=lambda n: json.dumps(direct) if (n == "direct_url.json" and direct) else None)


def test_a_file_edited_after_install_is_a_patch(tmp_path):
    (tmp_path / "toprope/proxy").mkdir(parents=True)
    (tmp_path / "toprope/proxy/__init__.py").write_bytes(b"changed")
    (tmp_path / "toprope/errors.py").write_bytes(b"same")
    d = fake_dist(tmp_path, {"toprope/proxy/__init__.py": b"original", "toprope/errors.py": b"same"})
    assert local_patches(dist=d) == [("module:proxy/__init__.py", "installed")]


def test_a_checkout_changed_since_its_tag_is_a_patch_unless_you_work_on_toprope_itself(tmp_path):
    co = tmp_path / "toprope-fork"
    (co / "src/toprope").mkdir(parents=True)
    (co / "src/toprope/tla.py").write_text("v1\n")
    git = lambda *a: subprocess.run(["git", "-C", str(co), *a], check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    git("-c", "user.email=t@example.com", "-c", "user.name=t", "add", ".")
    git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "v1")
    git("tag", "v0.1.0")
    (co / "src/toprope/tla.py").write_text("v1 patched\n")
    (co / "src/toprope/extra.py").write_text("new\n")
    d = fake_dist(co, {}, direct={"url": co.as_uri(), "dir_info": {"editable": True}})
    (tmp_path / "company").mkdir()
    assert local_patches(dist=d, cwd=tmp_path / "company") == [("module:extra.py", str(co.resolve())),
                                                                ("module:tla.py", str(co.resolve()))]
    assert local_patches(dist=d, cwd=co / "src") == []
    vcs = fake_dist(co, {}, direct={"url": "https://git.example.com/acme/toprope", "vcs_info": {"commit_id": "abc"}})
    assert local_patches(dist=vcs) == [("source:vcs", "https://git.example.com/acme/toprope")]


def test_toprope_installed_from_its_own_repository_is_not_a_patch(tmp_path):
    """A repository that depends on a Toprope release by its git URL is not patching it."""
    for url in ("https://github.com/steamshon/toprope", "https://github.com/SteamShon/toprope.git",
                "git+https://github.com/steamshon/toprope"):
        own = fake_dist(tmp_path, {}, direct={"url": url, "vcs_info": {"vcs": "git", "requested_revision": "v0.2.0"}})
        assert local_patches(dist=own) == [], url
    fork = fake_dist(tmp_path, {}, direct={"url": "https://github.com/someone/toprope", "vcs_info": {"vcs": "git"}})
    assert local_patches(dist=fork) == [("source:vcs", "https://github.com/someone/toprope")]
