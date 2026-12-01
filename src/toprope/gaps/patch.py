"""`local-patch`: Toprope run with changes of the repository's own (ADR-0063 §1).

Three ways a repository can run a changed Toprope, and how each is seen:
- **Installed from a release, then edited in place:** an installed file whose hash differs from
  the one the wheel recorded (`RECORD`). Coordinate `module:<path>`.
- **Installed from a local checkout** (a path or an editable install): the files under
  `src/toprope/` changed since the checkout's last tag, or since its last commit when it has no tag.
  Coordinate `module:<path>`. Working on Toprope itself (the working directory is inside that
  checkout) is not a patch.
- **Installed from a git URL other than Toprope's own** (a fork): the commit cannot be compared
  without the network, so it is one signal, `source:vcs`. Toprope's own repository, at a release
  tag or any commit of it, is not a patch.

The coordinate names Toprope's file, never the change; the source stays local in `where`.
"""
from __future__ import annotations

import base64
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


OFFICIAL = ("github.com/steamshon/toprope",)


def _official(url: str) -> bool:
    u = urlparse(url)
    path = f"{u.hostname or ''}{u.path}".lower().rstrip("/")
    path = path[:-4] if path.endswith(".git") else path
    return path in OFFICIAL


def _record_mismatches(dist: Any) -> list[str]:
    out = []
    for f in dist.files or []:
        if not f.hash or f.hash.mode != "sha256" or not str(f).endswith(".py"):
            continue
        p = Path(dist.locate_file(f))
        if not p.is_file():
            continue
        got = base64.urlsafe_b64encode(hashlib.sha256(p.read_bytes()).digest()).rstrip(b"=").decode()
        if got != f.hash.value:
            parts = Path(str(f)).parts
            out.append("/".join(parts[parts.index("toprope") + 1:]) if "toprope" in parts else str(f))
    return out


def _checkout_changes(root: Path) -> list[str]:
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout
    try:
        tags = git("tag", "--sort=-creatordate").split()
        base = tags[0] if tags else "HEAD"
        names = set(git("diff", "--name-only", base, "--", "src/toprope").split())
        names |= set(git("ls-files", "--others", "--exclude-standard", "--", "src/toprope").split())
    except (OSError, subprocess.CalledProcessError):
        return []
    return sorted(n[len("src/toprope/"):] for n in names if n.startswith("src/toprope/"))


def local_patches(dist: Any = None, cwd: Path | None = None) -> list[tuple[str, str]]:
    """(coordinate, where) for each change of the repository's own to the Toprope it runs."""
    from importlib.metadata import PackageNotFoundError, distribution
    try:
        dist = dist or distribution("toprope")
    except PackageNotFoundError:
        return []
    try:
        direct = json.loads(dist.read_text("direct_url.json") or "null")
    except (json.JSONDecodeError, TypeError):
        direct = None
    if not direct:
        return [(f"module:{m}", "installed") for m in _record_mismatches(dist)]
    if "vcs_info" in direct:
        return [] if _official(direct.get("url", "")) else [("source:vcs", direct.get("url", ""))]
    if "dir_info" in direct:
        root = Path(unquote(urlparse(direct.get("url", "")).path)).resolve()
        here = (cwd or Path.cwd()).resolve()
        if here == root or root in here.parents:
            return []                                  # working on Toprope itself
        return [(f"module:{m}", str(root)) for m in _checkout_changes(root)]
    return [(f"module:{m}", "installed") for m in _record_mismatches(dist)]


def record_patches(**kw: Any) -> int:
    from . import record
    found = local_patches(**kw)
    for coord, where in found:
        record("local-patch", coord, where, once=True)
    return len(found)


__all__ = ["local_patches", "record_patches"]
