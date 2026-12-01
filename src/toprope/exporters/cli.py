"""`toprope-export`: a declaration in another format, and what that format cannot hold (ADR-0064).

    toprope-export linkml shop.domain.yaml --out shop.linkml.yaml
    toprope-export --list

The declaration stays the source; an export is a view of it. What the format has no place for
(for LinkML: the actions, the matrix, preconditions, effects and more) is listed, one line each,
on standard error, so nothing is lost without saying so.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..errors import fixed


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="toprope-export", description=__doc__, allow_abbrev=False,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", nargs="?", help="the format (see --list)")
    ap.add_argument("declaration", nargs="?", help="a *.domain.yaml")
    ap.add_argument("--out", help="write here (default: print)")
    ap.add_argument("--list", action="store_true", help="list the exporters installed")
    return ap


def main(argv: list[str] | None = None) -> None:
    from ..decl import load_domain
    from . import exporter, kinds
    a = build_parser().parse_args(argv)
    if a.list:
        print("\n".join(kinds()))
        return
    if not (a.kind and a.declaration):
        raise SystemExit(fixed("give a format and a declaration", "e.g. `toprope-export linkml shop.domain.yaml`"))
    try:
        e = exporter(a.kind)
    except LookupError as err:
        raise SystemExit(f"error: {err}") from None
    out = e.export(load_domain(Path(a.declaration)))
    if a.out:
        Path(a.out).write_text(out.text)
        print(f"wrote {a.out}")
    else:
        print(out.text, end="")
    for line in out.lost:
        print(f"lost: {line}", file=sys.stderr)


__all__ = ["build_parser", "main"]
