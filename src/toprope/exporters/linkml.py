"""A declaration's semantic half as a LinkML schema (ADR-0064 §3.5).

LinkML's own generators then give OWL, SHACL, JSON Schema and more (`gen-owl`, `gen-shacl`, ...).
What it holds: each thing as a class with its id, its facts (typed, or an enum) and its links;
a required fact or link as `required`; an aggregate invariant that bounds one number
(`target.x >= N`, or `target.x == null or target.x <= N`) as `minimum_value` or `maximum_value`.
Everything else is lost, and said: the actions, the matrix, preconditions, effects, the other
invariants, timers, reactions, operations, reservations and handoffs.
"""
from __future__ import annotations

import re
from typing import Any

import yaml

from . import Exported

RANGE = {"string": "string", "integer": "integer", "number": "float", "boolean": "boolean", "datetime": "datetime"}
BOUND = re.compile(r"^(?:target\.(\w+) == null or )?target\.(\w+) (>=|<=) (-?\d+(?:\.\d+)?)$")


def _pascal(s: str) -> str:
    return "".join(w[:1].upper() + w[1:] for w in re.split(r"[_\-\s]+", s) if w)


class LinkMLExporter:
    kind = "linkml"

    def export(self, d: Any) -> Exported:
        lost: list[str] = []
        classes: dict[str, Any] = {}
        enums: dict[str, Any] = {}
        for obj, ot in d.objects.items():
            attrs: dict[str, Any] = {"id": {"identifier": True, "range": "string"}}
            for p, spec in ot.properties.items():
                a: dict[str, Any] = {}
                if spec.enum is not None:
                    name = f"{obj}{_pascal(p)}"
                    enums[name] = {"permissible_values": {str(v): {} for v in spec.enum}}
                    a["range"] = name
                else:
                    a["range"] = RANGE.get(spec.type or "string", "string")
                if not spec.optional:
                    a["required"] = True
                if getattr(spec, "description", None):
                    a["description"] = spec.description
                attrs[p] = a
            for lname, link in d.links.items():
                if link.from_ == obj:
                    a = {"range": link.to}
                    if link.required:
                        a["required"] = True
                    if link.cardinality in ("one-to-many", "many-to-many"):
                        a["multivalued"] = True
                    attrs[lname] = a
            classes[obj] = {**({"description": ot.description} if ot.description else {}), "attributes": attrs}
        for inv in d.invariants:
            m = BOUND.match(inv.check.strip()) if inv.scope == "aggregate" else None
            if m and (m.group(1) in (None, m.group(2))) and inv.on in classes \
                    and m.group(2) in classes[inv.on]["attributes"]:
                v = float(m.group(4)) if "." in m.group(4) else int(m.group(4))
                classes[inv.on]["attributes"][m.group(2)]["minimum_value" if m.group(3) == ">=" else "maximum_value"] = v
            else:
                lost.append(f"invariant {inv.id} ({inv.scope}): `{inv.check}`")
        if d.actions:
            lost.append(f"{len(d.actions)} action(s), with their actors, params, preconditions and effects: "
                        + ", ".join(sorted(d.actions)))
        for obj, tr in d.transitions.items():
            lost.append(f"the transition matrix of {obj} (its stage field {tr.field} is kept, as an enum)")
        for name, xs in (("timer", d.timers), ("reaction", d.reactions), ("operation", d.operations),
                         ("reservation", d.reservations), ("handoff", d.handoffs)):
            if xs:
                lost.append(f"{len(xs)} {name}(s): {', '.join(sorted(xs))}")
        if d.roles:
            lost.append(f"the roles: {', '.join(d.roles)}")
        schema = {"id": f"https://example.org/{d.domain}", "name": d.domain,
                  "description": f"The semantic half of the Toprope declaration {d.domain}@{d.version} "
                                 "(written by `toprope-export linkml`; the declaration is the source).",
                  "prefixes": {"linkml": "https://w3id.org/linkml/"}, "imports": ["linkml:types"],
                  "default_range": "string", "classes": classes}
        if enums:
            schema["enums"] = enums
        return Exported(yaml.safe_dump(schema, sort_keys=False, allow_unicode=True), lost)


__all__ = ["LinkMLExporter"]
