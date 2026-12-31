"""One report for CI (ADR-0060 §6): the harness, its mutants and TLC, as JSON.

It needs no network and no LLM: the harness, the mutants and the replay run in this process, and
TLC runs from a jar on disk (pinned and verified by `tools/fetch_tlc.sh`).
"""

from __future__ import annotations

import tempfile
from importlib import metadata
from pathlib import Path
from typing import Any

from ..decl.models import Domain
from .mutants import run_mutants, run_surface_mutants
from .run import run_harness


def _version() -> str:
    try:
        return metadata.version("toprope")
    except metadata.PackageNotFoundError:
        return "unknown"


def ci_report(d: Domain, *, levels: tuple[str, ...], attached: dict[str, Any] | None = None,
              examples: int = 200, depth: int = 5, tlc: str | None = None) -> dict[str, Any]:
    attached = attached or {}
    r = run_harness(d, levels=levels, explore_examples=examples, explore_depth=depth, attached=attached)
    level = next((lv for lv in levels if lv in attached), None)
    muts = run_surface_mutants(d, level, attached[level]) if level else run_mutants(d)
    tla = None
    if tlc:
        from ..tla.tlc import PASSING, followed, model_check
        with tempfile.TemporaryDirectory() as out:
            tla = model_check(d, Path(tlc).resolve(), Path(out), d.domain)
        tla["passes"] = tla["judged"] in PASSING
        tla.pop("trace", None)          # a path in a directory that no longer exists
    c = r.coverage["cells"]
    ok = r.ok and not muts["survived"] and (tla is None or tla["passes"])
    lines = [r.summary(), f"mutants: {len(muts['killed'])} of {muts['total']} caught"
             + "".join(f"\n  survived {m['mutant']}: {m['break']}" for m in muts["survived"])]
    if tla is not None:
        lines.append(f"tlc: {tla['judged']}; {tla['distinct_states']} distinct states{followed(tla)}")
    return {
        "ok": ok,
        "toprope": {"version": _version()},
        "domain": {"name": d.domain, "version": d.version},
        "levels": list(levels),
        "cells": {"decided": c["decided"], "covered": c["covered"], "undecided": len(c["undecided"]),
                  "without_an_instance": len(c["gaps"])},
        "exploration": r.exploration,
        "findings": [f for f in r.to_json()["findings"]],
        "harness": r.to_json(),
        "mutants": muts,
        "tlc": tla,
        "summary": "\n".join(lines),
    }


__all__ = ["ci_report"]
