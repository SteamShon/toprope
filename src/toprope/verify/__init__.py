"""`toprope-verify`: whether an ontology's rules can be broken, as one versioned report (ADR-0064 §3).

The report is the contract other tools build on. Its shape is `schema/verify-report.v1.schema.json`;
a change that breaks it raises `REPORT_VERSION`. It holds, for one declaration:

- `ok`: no finding, no surviving mutant, and TLC (if run) passed;
- `checks`: what ran and how far: the harness's cells, the mutants caught, the exploration's
  bounds and whether it finished, TLC's verdict;
- `findings`: each break, with the check that found it and, where there is one, the shortest flow;
- `stories`: those flows told in the domain's words;
- `left_out`: what a check could not cover (elements the TLA+ export leaves out, an exploration
  that stopped at its bound);
- `proposed`: elements no person has confirmed yet; a draft is verified, but nothing enforces it.

It runs the same checks as `toprope-harness --ci` (ADR-0060 §6): no network and no LLM.
"""
from __future__ import annotations

from typing import Any

REPORT_VERSION = 1


def verify(d: Any, *, levels: tuple[str, ...] = ("model", "execution", "mcp"), tlc: str | None = None,
           examples: int = 200, depth: int = 5, source: dict[str, Any] | None = None) -> dict[str, Any]:
    from ..decl.provenance import proposed_elements
    from ..harness.ci import ci_report
    from ..tla import export
    ci = ci_report(d, levels=levels, examples=examples, depth=depth, tlc=tlc)
    findings: list[dict[str, Any]] = [
        {"check": "harness", "kind": f["kind"], "level": f["level"], "case": f["case"], "detail": f["detail"]}
        for f in ci["findings"]]
    findings += [{"check": "mutants", "kind": "mutant-survived", "level": "", "case": m["mutant"],
                  "detail": {"break": m["break"]}} for m in ci["mutants"]["survived"]]
    tla = ci["tlc"]
    if tla is not None and not tla["passes"]:
        findings.append({"check": "tlc", "kind": "tlc", "level": "model", "case": str(tla["judged"]),
                         "detail": {k: v for k, v in tla.items() if k not in ("passes",)}})
    try:
        tla_left = dict(export(d).left_out)
    except Exception as e:                      # noqa: BLE001 - the report says what it could not do
        tla_left = {"*": f"the TLA+ export failed: {type(e).__name__}: {e}"}
    ex = ci["exploration"] or {}
    left_out: dict[str, Any] = {"tla": tla_left}
    if ex and not ex.get("complete", True) and not ex.get("counterexample"):     # a found break also stops it
        left_out["exploration"] = (f"stopped at depth {ex.get('depth')} or {ex.get('max_states')} states; "
                                   "a longer flow was not tried")
    proposed = proposed_elements(d.model_dump(mode="json", by_alias=True, exclude_none=True))
    return {
        "report_version": REPORT_VERSION,
        "ok": ci["ok"],
        "toprope": ci["toprope"],
        "ontology": {"name": d.domain, "version": d.version, "source": source or {"kind": "declaration"}},
        "checks": {
            "harness": {"ok": ci["harness"]["ok"], "levels": ci["levels"], "cells": ci["cells"]},
            "mutants": {"total": ci["mutants"]["total"], "killed": len(ci["mutants"]["killed"]),
                        "survived": [m["mutant"] for m in ci["mutants"]["survived"]]},
            "exploration": {k: ex[k] for k in ("mode", "depth", "max_states", "states", "complete")
                            if ex.get(k) is not None} if ex else None,
            "tlc": None if tla is None else {"verdict": tla["judged"], "passes": tla["passes"],
                                             "distinct_states": tla.get("distinct_states")},
        },
        "findings": findings,
        "stories": list(ci["harness"].get("stories") or []),
        "left_out": left_out,
        "proposed": list(proposed),
        "summary": ci["summary"],
    }


__all__ = ["REPORT_VERSION", "verify"]
