"""`toprope-gaps`: what Toprope lacked where you used it, and which layer fixes it (ADR-0063 §3).

    toprope-gaps                                   # the gaps this repository recorded
    toprope-gaps --domain billing.domain.yaml      # and what it adds to the domain it builds on

Toprope writes a gap signal to `.toprope/gaps.jsonl` where it refuses a construct it has not
built, leaves an element out of a model, or raises an error it marks as its own gap. With
`--domain`, a declaration that names `builds_on` is compared with that domain, and each addition
to the domain's objects is recorded. Nothing is sent anywhere.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..errors import fixed


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="toprope-gaps", description=__doc__, allow_abbrev=False,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log", help="the gap log (default: .toprope/gaps.jsonl here or above, or $TOPROPE_GAPS)")
    ap.add_argument("--domain", action="append", default=[], metavar="DECLARATION",
                    help="compare a declaration with the domain it `builds_on` first (repeatable)")
    ap.add_argument("--json", action="store_true", help="print the rows as JSON")
    return ap


def main(argv: list[str] | None = None) -> None:
    import os

    from . import ENV, log_path, read
    from .report import compare, lines, report
    a = build_parser().parse_args(argv)
    if a.log:
        os.environ[ENV] = a.log
    path = log_path()
    if path is None and not a.log:
        raise SystemExit(fixed("no gap log here: no `.toprope/` folder in this directory or above, and "
                               f"{ENV} is off or unset", "run it in the repository that uses Toprope, or give --log"))
    notes = []
    for decl in a.domain:
        c = compare(Path(decl))
        if c.get("problem"):
            notes.append(f"{decl}: {c['problem']}")
        elif c.get("builds_on"):
            notes.append(f"{decl} builds on {c['builds_on']}: {c['additions']} addition(s) to its objects"
                         + (f"; {c['newer']}" if c.get("newer") else ""))
        else:
            notes.append(f"{decl}: no `builds_on`, so there is no domain to compare with")
    rows = report(read(path) if path else [])
    if a.json:
        print(json.dumps({"log": str(path) if path else None, "notes": notes, "gaps": rows}, indent=2))
        return
    for n in notes:
        print(n)
    for ln in lines(rows):
        print(ln)


__all__ = ["build_parser", "main"]
