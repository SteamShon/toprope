"""`toprope-gaps`: what Toprope lacked where you used it, and which layer fixes it (ADR-0063 §3).

    toprope-gaps                                   # the gaps this repository recorded
    toprope-gaps --domain billing.domain.yaml      # and what it adds to the domain it builds on
    TOPROPE_TOKEN=t-dana toprope-gaps export left-out tla:non-integer-number --identity static:ids.yaml
    toprope-gaps missing Campaign.daily_cap --source-kind platform-api --question "What is the cap?"

Toprope writes a gap signal to `.toprope/gaps.jsonl` where it refuses a construct it has not
built, leaves an element out of a model, or raises an error it marks as its own gap. With
`--domain`, a declaration that names `builds_on` is compared with that domain, and each addition
to the domain's objects is recorded. Nothing is sent anywhere.

`missing` records a question the base could not answer because no source holds the fact
(ADR-0072 §3): the fact's coordinate, the kind of source that would hold it, and the question. It
stays in this repository; the report counts them by coordinate and source kind.

`export` writes one gap's proposal file, for a person to send to the layer's maintainers
(ADR-0063 §4): the coordinate, or with `--shape --domain FILE` the smallest part of the
declaration that raised it, every name renamed and every string and number dropped. A person
runs it at a terminal and reads the file first; an agent cannot.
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
    sub = ap.add_subparsers(dest="cmd", metavar="{missing,export}")
    ms = sub.add_parser("missing", help="record a question no source could answer (ADR-0072 §3)")
    ms.add_argument("coord", help="the fact's coordinate, e.g. Campaign.daily_cap")
    from . import SOURCE_KINDS
    ms.add_argument("--source-kind", required=True, choices=SOURCE_KINDS, help="the kind of source that would hold it")
    ms.add_argument("--question", default="", help="the question, in the asker's words (kept locally)")
    ex = sub.add_parser("export", help="as a person: write one gap's proposal file to send upstream")
    ex.add_argument("kind", help="the gap's kind, as `toprope-gaps` lists it")
    ex.add_argument("coord", help="the gap's coordinate, as `toprope-gaps` lists it")
    ex.add_argument("--identity", required=True, help="static:FILE, jwt or git: who you are (a person)")
    ex.add_argument("--shape", action="store_true", help="add the anonymous shape (when the maintainers ask)")
    ex.add_argument("--from", dest="source", metavar="DECLARATION",
                    help="with --shape: the declaration the signal came from")
    ex.add_argument("--out", help="the file to write (default: gap-<kind>-<coordinate>.yaml here)")
    return ap


def export(a, rows) -> None:
    """A person reads the proposal at a terminal, then it is written. Toprope never sends it."""
    import os
    import sys

    import yaml

    from ..adapters.mcp.cli import open_identity
    from ..decl import load_yaml
    from .export import default_out, proposal
    caller = open_identity(a.identity).resolve(os.environ.get("TOPROPE_TOKEN"))
    if caller is None:
        raise SystemExit(fixed("TOPROPE_TOKEN is missing or does not resolve to a caller",
                               "set TOPROPE_TOKEN to your token in the identity file"))
    if caller.actor.kind != "person":
        raise SystemExit(fixed(f"{caller.actor.id} is an agent; only a person exports a gap (ADR-0063 §4)",
                               "ask the person the agent acts for to run it"))
    if a.shape and not a.source:
        raise SystemExit(fixed("--shape needs --from", "give the declaration the signal came from"))
    raw = load_yaml(Path(a.source).read_text()) if a.shape else None
    try:
        p = proposal(a.kind, a.coord, rows, raw=raw)
    except ValueError as e:
        raise SystemExit(f"error: {e}") from None
    text = yaml.safe_dump(p, sort_keys=False, allow_unicode=True)
    if not sys.stdin.isatty():
        raise SystemExit(fixed("exporting a gap requires a person at a terminal",
                               "run it yourself on your terminal, and read the file before you answer"))
    out = Path(a.out) if a.out else default_out(a.kind, a.coord)
    print(text)
    if input(f"write this to {out}, for you to send? [y/N] ").strip().lower() != "y":
        raise SystemExit(fixed("not written", "answer `y` to write it"))
    out.write_text(text)
    print(f"wrote {out}. Toprope sends nothing: send it yourself where the {p['layer']}'s maintainers "
          "take proposals.")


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
    if a.cmd == "missing":
        from . import missing_source
        try:
            missing_source(a.coord, a.source_kind, question=a.question)
        except ValueError as e:
            raise SystemExit(f"error: {e}") from None
        print(f"recorded missing-source: {a.coord} from a {a.source_kind} source, in {path}")
        return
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
    from .patch import record_patches
    record_patches()
    rows = report(read(path) if path else [])
    if a.cmd == "export":
        export(a, rows)
        return
    if a.json:
        print(json.dumps({"log": str(path) if path else None, "notes": notes, "gaps": rows}, indent=2))
        return
    for n in notes:
        print(n)
    for ln in lines(rows):
        print(ln)


__all__ = ["build_parser", "main"]
