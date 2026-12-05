"""A binding change is a decision (ADR-0072 §1, §4).

Which team holds a role, which system runs an action, which source a fact is read from, and which
running parts carry a unit (`runs_on`) are decisions someone made from facts. The change check lists
what a binding changed, and warns about each change no decision record names: a record whose
`changes` hold `{kind: binding, ref: <binding_ref(new)>}`.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

FIELDS = ("roles", "actions", "observed", "runs_on")


def binding_ref(b: Any) -> str:
    """`<binding>@<content>`: the id a decision names a binding version by."""
    body = {f: getattr(b, f) for f in FIELDS}
    return f"{b.binding}@{hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]}"


def binding_changes(new: Any, old: Any) -> list[str]:
    """Each key a binding added, changed or removed: `runs_on.refund_order`, `roles.support`."""
    out = []
    for f in FIELDS:
        a, b = getattr(old, f) if old is not None else {}, getattr(new, f) if new is not None else {}
        out += [f"{f}.{k}" for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
    return out


def undecided(new: Any, old: Any, decisions: list[dict[str, Any]] | None) -> list[tuple[str, str, str]]:
    """(severity, where, message) for a binding's changes. Warned when no decision names the new
    binding; info when one does, with its id."""
    if new is None or old is None:
        return []
    changed = binding_changes(new, old)
    if not changed:
        return []
    ref = binding_ref(new)
    by = [d for d in decisions or [] if any(c.get("kind") == "binding" and c.get("ref") == ref for c in d["changes"])]
    if by:
        ids = ", ".join(f"{d['id']} ({d['status']})" for d in by)
        return [("info", f"binding.{k}", f"binding {new.binding} changes {k}, decided in {ids}") for k in changed]
    return [("warning", f"binding.{k}",
             f"binding {new.binding} changes {k} with no decision recorded; record one naming "
             f"{{kind: binding, ref: {ref}}}, with the question and the facts it was made from (ADR-0072)")
            for k in changed]


__all__ = ["binding_changes", "binding_ref", "undecided"]
