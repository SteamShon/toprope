"""Generate schema/domain.v1.schema.json, representation.v1.schema.json and composition.v1.schema.json.

The source of truth for the language is docs/domain-schema.md (ADR-0023). This file encodes
it for machines. Run: uv run python tools/gen_schema.py
"""
import json
from pathlib import Path

from toprope.kernel import CATALOG as KERNEL_SERVICES

EXPR = {"type": "string", "description": "check-language expression (docs/domain-schema.md)"}
ID = {"type": "string", "pattern": r"^[A-Za-z_][A-Za-z0-9_-]*$"}
SCALAR_TYPES = ["string", "integer", "number", "boolean", "datetime"]


def obj(props, required=(), extra=False, **kw):
    return {"type": "object", "properties": props, "required": list(required),
            "additionalProperties": extra, **kw}


source = obj({"kind": {"enum": ["system", "record", "interview", "use", "policy"]},
              "ref": {"type": "string"}, "quote": {"type": "string"}}, ["kind"])
prov = {"source": {"$ref": "#/$defs/source"},
        "status": {"enum": ["proposed", "confirmed", "unknown"]}}


def with_prov(props, required=(), **kw):
    return obj({**props, **prov}, required, **kw)


typed = {"type": {"enum": SCALAR_TYPES}, "enum": {"type": "array", "items": {"type": "string"}},
         "ref": {"type": "string"}, "many": {"type": "boolean"}, "optional": {"type": "boolean"}}
property_ = obj({"type": {"enum": SCALAR_TYPES}, "enum": {"type": "array", "items": {"type": "string"}},
                 "optional": {"type": "boolean"}, "min": {"type": "number"}, "max": {"type": "number"},
                 "read": {"type": "array", "items": {"type": "string"},
                          "description": "roles that may read it (ADR-0042); defined, M0b"}},
                oneOf=[{"required": ["type"]}, {"required": ["enum"]}])
param = obj(typed, oneOf=[{"required": ["type"]}, {"required": ["enum"]}, {"required": ["ref"]}])
deny = with_prov({"deny": {"type": "string"}}, ["deny"])
cell = {"oneOf": [
    {"type": "string"},  # target state | "n/a" | "undecided"
    deny,
    with_prov({"to": {"type": "string"}}, ["to"]),
    with_prov({"by_role": {"type": "object", "additionalProperties": {"oneOf": [{"type": "string"}, deny]}}},
              ["by_role"]),
]}
actor_rule = {"oneOf": [{"type": "string"}, obj({"role": {"type": "string"}, "where": EXPR}, ["role"])]}
effect = {"oneOf": [  # `create` is not in v1
    obj({"set": {"type": "object", "additionalProperties": {"type": ["string", "number", "boolean", "null"]}}},
        ["set"]),
    obj({"call": {"enum": list(KERNEL_SERVICES)},   # kernel services (ADR-0028, ADR-0029), from the catalog
         "with": {"type": "object", "additionalProperties": EXPR},
         "reply": {"type": "string"}}, ["call", "reply"]),
]}
precondition = with_prov({"id": ID, "check": EXPR, "reason": {"type": "string"}}, ["id", "check", "reason"])
action = with_prov({
    "description": {"type": "string"},
    "actor": {"type": "array", "items": actor_rule, "minItems": 1},
    "target": {"type": "string"}, "creates": {"type": "string"},
    "params": {"type": "object", "additionalProperties": param},
    "preconditions": {"type": "array", "items": precondition},
    "effects": {"type": "array", "items": effect},
    "records_decision": {"type": "boolean", "description": "a work decision; such an action also takes an "
                         "optional `rationale` (string), which it may not declare (ADR-0041)"},
    "event": {"type": "string"},
    "applies_in": {"type": "array", "items": {"type": "string"}},
    "requires": {"enum": ["human"]},
    "approvals": obj({"count": {"type": "integer", "minimum": 1}, "from_role": {"type": "string"},
                      "distinct": {"type": "boolean"}, "within": {"$ref": "#/$defs/fixed_duration"}},
                     ["count", "from_role"]),
}, ["description", "actor"], oneOf=[{"required": ["target"]}, {"required": ["creates"]}])
duration = {"oneOf": [
    obj({"days": {"type": "number"}, "hours": {"type": "number"}, "minutes": {"type": "number"}},
        minProperties=1, maxProperties=1),
    obj({"field": {"type": "string"}, "unit": {"enum": ["days", "hours", "minutes"]}}, ["field", "unit"]),
]}
step = obj({
    "actor": {"type": "object", "minProperties": 1},
    "do": {"type": "string"}, "read": {"type": "object"}, "advance": duration["oneOf"][0],
    "target": {"type": "string"}, "params": {"type": "object"}, "expect": {"type": "object"},
}, oneOf=[{"required": ["do", "actor"]}, {"required": ["read", "actor"]}, {"required": ["advance"]}])

domain = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://toprope.dev/schema/domain.v1.schema.json",
    "title": "Toprope domain declaration v1 (docs/domain-schema.md, ADR-0023)",
    "$defs": {"source": source, "fixed_duration": obj(
        {"days": {"type": "number"}, "hours": {"type": "number"}, "minutes": {"type": "number"}}, minProperties=1)},
    **obj({
        "domain": ID, "version": {"type": "integer", "minimum": 1}, "owner": {"type": "string"},
        "builds_on": {"description": "the domain declaration this one builds on (ADR-0063 §2)", "oneOf": [
            {"type": "string", "pattern": r"^[A-Za-z_][A-Za-z0-9_-]*@[0-9]+$"},
            obj({"domain": ID, "version": {"type": "integer", "minimum": 1}, "from": {"type": "string"}},
                ["domain", "version"])]},
        "purpose": obj({"problem": {"type": "string"},
                        "success_metric": obj({"name": {"type": "string"}, "definition": {"type": "string"},
                                               "direction": {"enum": ["up", "down"]}}, ["name", "direction"]),
                        "announcement": {"type": "string"}}, ["problem"]),
        "glossary": {"type": "object", "additionalProperties": {"type": "string"}},
        "roles": {"type": "array", "items": {"type": "string"}},
        "objects": {"type": "object", "additionalProperties": with_prov(
            {"description": {"type": "string"}, "properties": {"type": "object", "additionalProperties": property_},
             "read": {"type": "array", "items": {"type": "string"},
                      "description": "roles that may read objects of this type (ADR-0042); defined, M0b"}})},
        "links": {"type": "object", "additionalProperties": with_prov(
            {"from": {"type": "string"}, "to": {"type": "string"},
             "cardinality": {"enum": ["one-to-one", "one-to-many", "many-to-one", "many-to-many"]},
             "required": {"type": "boolean"}}, ["from", "to", "cardinality"])},
        "actions": {"type": "object", "additionalProperties": action},
        "transitions": {"type": "object", "additionalProperties": obj(
            {"field": {"type": "string"}, "initial": {"type": "string"},
             "matrix": {"type": "object", "additionalProperties": {"type": "object", "additionalProperties": cell}}},
            ["field", "matrix"])},
        "invariants": {"type": "array", "items": with_prov(
            {"id": ID, "on": {"type": "string"}, "check": EXPR, "reason": {"type": "string"},
             "scope": {"enum": ["aggregate", "cross"]}, "enforced_by": {"type": "string"},
             "within": {"type": "integer", "minimum": 0,
                        "description": "consecutive explored states a cross invariant may be broken (ADR-0060)"}},
            ["id", "on", "check", "reason"],
            # enforced_by and within only with cross (ADR-0023, ADR-0060): cross without enforced_by
            # is checked by the harness and TLC, not guarded
            allOf=[{"if": {"properties": {"scope": {"const": "cross"}}, "required": ["scope"]},
                    "then": {},
                    "else": {"allOf": [{"not": {"required": ["enforced_by"]}}, {"not": {"required": ["within"]}}]}}])},
        "operations": {"type": "object", "description": "one request that writes several objects in order (ADR-0060)",
                       "additionalProperties": with_prov({
                           "description": {"type": "string"},
                           "actor": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                           "params": {"type": "object", "additionalProperties": param},
                           "steps": {"type": "array", "minItems": 1, "items": obj(
                               {"do": {"type": "string"}, "target": EXPR,
                                "params": {"type": "object", "additionalProperties": EXPR}}, ["do", "target"])},
                           "retries": {"type": "integer", "minimum": 0},
                           "resume": {"type": "boolean"}}, ["description", "actor", "steps"])},
        "reservations": {"type": "object", "description": "a guard over other objects (ADR-0015, ADR-0062)",
                         "additionalProperties": with_prov(
            {"on": {"type": "string"}, "key": EXPR, "while_in": {"type": "array", "items": {"type": "string"}, "minItems": 1},
             "capacity": {"type": ["integer", "null"], "minimum": 1, "description": "null: any number of claims"},
             "blocks": {"type": "array", "items": {"type": "string"},
                        "description": "actions on the keyed object refused while a claim is held"}},
            ["on", "key", "while_in"])},
        "timers": {"type": "object", "additionalProperties": with_prov(
            {"on": {"type": "string"}, "in_state": {"type": "string"}, "after": duration, "do": {"type": "string"}},
            ["on", "in_state", "after", "do"])},
        "reactions": {"type": "object", "additionalProperties": with_prov(
            {"on": {"type": "string"},
             "when": {"type": "string", "description": "check-language expression over `new` and `old`"},
             "to": {"type": "string", "description": "`referrers('LINK')`, or a link of `on`"},
             "do": {"type": "string"}},
            ["on", "when", "to", "do"])},
        "functions": {"type": "object", "additionalProperties": obj(
            {"description": {"type": "string"}, "inputs": {"type": "object", "additionalProperties": param},
             "output": param, "examples": {"type": "array", "minItems": 1, "items": obj(
                 {"in": {"type": "object"}, "out": {}}, ["in", "out"])}},
            ["inputs", "output", "examples"])},
        "external": {"type": "object", "additionalProperties": obj(
            {"description": {"type": "string"}, "actions": {"type": "array", "items": {"type": "string"}}},
            ["actions"])},
        "rules": {"type": "object", "description":
                  "outcome rules (ADR-0048): whatever action brings `on` about, its actor must meet `requires`",
                  "additionalProperties": with_prov({
                      "on": {"type": "string", "description": "<Object>.<state> or <Object>.<property>"},
                      "requires": {"oneOf": [{"const": "human"},
                                             obj({"roles": {"type": "array", "items": {"type": "string"}, "minItems": 1}}, ["roles"]),
                                             obj({"check": EXPR}, ["check"])]},
                      "reason": {"type": "string"}}, ["on", "requires", "reason"])},
        "handoffs": {"type": "object", "additionalProperties": with_prov(
            {"when": obj({"action": {"type": "string"}, "outcome": {"enum": ["ok"]}}, ["action"]),
             "to": obj({"domain": ID, "interface": {"type": "string", "pattern": r"^[0-9]+\.x$"},
                        "action": {"type": "string"}},
                       ["domain", "interface", "action"]),
             "target": EXPR,
             "params": {"type": "object", "additionalProperties": EXPR}}, ["when", "to", "target"])},
        "world": obj({"fixtures": {"type": "array", "items": {
            "type": "object", "minProperties": 1, "maxProperties": 1,
            "additionalProperties": obj({"id": {"type": "string"}}, ["id"], extra=True)}},
            "actors": {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "string"}}}}),
        "scenarios": {"type": "array", "items": obj(
            {"id": ID, "given": {"type": "object"}, "steps": {"type": "array", "items": step, "minItems": 1}},
            ["id", "steps"])},
    }, ["domain", "version"]),
}

view_field_list = {"type": "array", "items": {"type": "string"}}
section = obj({"title": {"type": "string"}, "fields": view_field_list, "component": {"type": "string"}}, ["title"])
replace_or = lambda items: {"oneOf": [{"type": "array", "items": items}, obj({"replace": {"type": "array", "items": items}}, ["replace"])]}  # noqa: E731
views = {"type": "object", "additionalProperties": obj({
    "list": obj({"columns": replace_or({"type": "string"}), "group_by": {"type": "string"}, "sort": {"type": "string"}}),
    "detail": obj({"sections": replace_or(section), "actions": replace_or({"type": "string"})}),
    "board": obj({"by": {"type": "string"}}, ["by"]),
})}  # closed set of view kinds: a typo such as `detial` is an error
representation = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://toprope.dev/schema/representation.v1.schema.json",
    "title": "Toprope representation and host overlay v1 (ADR-0008)",
    "oneOf": [
        obj({"representation": ID, "version": {"type": "integer"},
             "targets": obj({"domain": {"type": "string"}, "interface": {"type": "string"}}, ["domain", "interface"]),
             "views": views,
             "forms": {"type": "object", "additionalProperties": obj(
                 {"fields": view_field_list, "confirm": {"type": "string"}})},
             "aliases": {"type": "object", "additionalProperties": {"type": "string"}}},
            ["representation", "version", "targets"]),
        obj({"overlay": ID,
             "extends": obj({"representation": {"type": "string"}, "version": {"type": "string"}},
                            ["representation", "version"]),
             "targets": obj({"domain": {"type": "string"}, "interface": {"type": "string"}}, ["domain", "interface"]),
             "components": {"type": "object", "additionalProperties": obj(
                 {"package": {"type": "string"}, "props_from": view_field_list, "props": view_field_list})},
             "aliases": {"type": "object", "additionalProperties": {"type": "string"}},
             "views": views},
            ["overlay", "extends", "targets"]),
    ],
}

composition = {   # ADR-0026: a system of domains, joined only through published interfaces
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://toprope.dev/schema/composition.v1.schema.json",
    **obj({"composition": ID, "version": {"type": "integer", "minimum": 1},
           "members": {"type": "object", "minProperties": 1, "propertyNames": ID, "additionalProperties": obj(
               {"declaration": {"type": "string"}, "interface": {"type": "integer", "minimum": 1}}, ["declaration"])},
           "wiring": {"type": "array", "items": obj(
               {"from": {"type": "string", "pattern": r"^[A-Za-z_][A-Za-z0-9_-]*\..+$"},
                "to": {"type": "string", "pattern": r"^[A-Za-z_][A-Za-z0-9_-]*\..+$"}}, ["from", "to"])}},
          ["composition", "version", "members"]),
}

STR = {"type": "string"}
NULL_OR = lambda t: {"anyOf": [t, {"type": "null"}]}                    # noqa: E731
verify_report = {   # ADR-0064 §3: the stable contract of `toprope-verify`; a breaking change raises report_version
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://toprope.dev/schema/verify-report.v1.schema.json",
    "title": "toprope-verify report, version 1 (ADR-0064)",
    **obj({
        "report_version": {"const": 1},
        "ok": {"type": "boolean"},
        "toprope": obj({"version": STR}, ["version"], extra=True),
        "ontology": obj({"name": STR, "version": {"type": "integer"},
                         "source": obj({"kind": STR}, ["kind"], extra=True)}, ["name", "version", "source"]),
        "checks": obj({
            "harness": obj({"ok": {"type": "boolean"}, "levels": {"type": "array", "items": STR},
                            "cells": {"type": "object"}}, ["ok", "levels", "cells"]),
            "mutants": obj({"total": {"type": "integer"}, "killed": {"type": "integer"},
                            "survived": {"type": "array", "items": STR}}, ["total", "killed", "survived"]),
            "exploration": NULL_OR(obj({"mode": STR, "depth": {"type": "integer"}, "max_states": {"type": "integer"},
                                        "states": {"type": "integer"}, "complete": {"type": "boolean"}},
                                       extra=True)),
            "tlc": NULL_OR(obj({"verdict": STR, "passes": {"type": "boolean"},
                                "distinct_states": NULL_OR({"type": "integer"})}, ["verdict", "passes"])),
        }, ["harness", "mutants", "exploration", "tlc"]),
        "findings": {"type": "array", "items": obj(
            {"check": {"enum": ["harness", "mutants", "tlc"]}, "kind": STR, "level": STR, "case": STR,
             "detail": {"type": "object"}}, ["check", "kind", "level", "case", "detail"])},
        "stories": {"type": "array", "items": STR},
        "left_out": obj({"tla": {"type": "object", "additionalProperties": STR}, "exploration": STR}, ["tla"]),
        "proposed": {"type": "array", "items": STR},
        "summary": STR,
    }, ["report_version", "ok", "toprope", "ontology", "checks", "findings", "stories", "left_out", "proposed",
        "summary"]),
}

out = Path(__file__).resolve().parents[1] / "schema"
out.mkdir(exist_ok=True)
(out / "domain.v1.schema.json").write_text(json.dumps(domain, indent=2) + "\n")
(out / "representation.v1.schema.json").write_text(json.dumps(representation, indent=2) + "\n")
(out / "composition.v1.schema.json").write_text(json.dumps(composition, indent=2) + "\n")
(out / "verify-report.v1.schema.json").write_text(json.dumps(verify_report, indent=2) + "\n")
print("wrote", out / "domain.v1.schema.json", out / "representation.v1.schema.json", out / "composition.v1.schema.json")
