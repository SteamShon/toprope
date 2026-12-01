"""`toprope-verify`: can this ontology's rules be broken? One versioned JSON report (ADR-0064 §3).

    toprope-verify shop.domain.yaml                            # a declaration
    toprope-verify shop.domain.yaml --json report.json --tlc tla2tools.jar
    toprope-verify --from openapi api.yaml --domain shop       # a draft an importer makes first

It runs the harness, its mutants, the joint explorer and, with --tlc, TLC: the checks of
`toprope-harness --ci`. The report's shape is `schema/verify-report.v1.schema.json`, versioned by
`report_version`. With --from, the source is drafted by that importer (`toprope-import --list`)
and verified as a draft: its elements are `proposed`, and the report lists them. Exit status 1 if
anything breaks.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..errors import fixed


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="toprope-verify", description=__doc__, allow_abbrev=False,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("declaration", nargs="?", help="a *.domain.yaml (or, with --from, the source to import)")
    ap.add_argument("--from", dest="kind", metavar="KIND", help="draft the source with this importer first")
    ap.add_argument("--domain", help="with --from: the draft's domain name")
    ap.add_argument("--via", help="with --from: the reader (default: a file)")
    ap.add_argument("--levels", default="model,execution,mcp", help="comma-separated levels (default: all three)")
    ap.add_argument("--tlc", metavar="JAR", help="model-check with this pinned tla2tools.jar")
    ap.add_argument("--depth", type=int, default=5, help="exploration depth")
    ap.add_argument("--examples", type=int, default=200, help="exploration examples (0 disables)")
    ap.add_argument("--json", metavar="FILE", help="write the report here (default: print it)")
    return ap


def _draft(a: argparse.Namespace):
    from ..decl import Domain
    from ..importers import import_source
    if not a.domain:
        raise SystemExit(fixed("--from needs --domain", "give the draft's domain name"))
    try:
        out = import_source(a.kind, a.declaration, domain=a.domain, via=a.via)
    except (ValueError, LookupError, OSError) as e:
        raise SystemExit(f"error: {e}") from None
    return Domain.model_validate(out["draft"]), {"kind": a.kind, "ref": a.declaration,
                                                 "questions": len(out.get("questions") or [])}


def main(argv: list[str] | None = None) -> None:
    from pydantic import ValidationError

    from ..decl import load_domain
    from . import verify
    a = build_parser().parse_args(argv)
    if not a.declaration:
        raise SystemExit(fixed("no ontology given", "give a *.domain.yaml, or --from KIND SOURCE --domain NAME"))
    try:
        if a.kind:
            d, source = _draft(a)
        else:
            d, source = load_domain(Path(a.declaration)), {"kind": "declaration", "ref": a.declaration}
    except ValidationError as e:
        raise SystemExit(fixed(f"{a.declaration} is not a valid declaration:\n{e}", "fix what is listed, then verify again"))
    report = verify(d, levels=tuple(x for x in a.levels.split(",") if x), tlc=a.tlc, examples=a.examples,
                    depth=a.depth, source=source)
    text = json.dumps(report, indent=2, default=str)
    if a.json:
        Path(a.json).write_text(text)
        print(report["summary"])
    else:
        print(text)
    sys.exit(0 if report["ok"] else 1)


__all__ = ["build_parser", "main"]
