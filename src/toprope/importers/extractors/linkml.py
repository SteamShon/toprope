"""LinkML and SHACL → the semantic half of a proposed draft (ADR-0064 §3.4).

Both describe what there is, and check it in a closed world, as the gate reads it. Neither has
actions, so the draft gets things, facts, links and invariants, and a question asking which
actions change each thing.

**LinkML** (a YAML schema):

| The schema | The draft |
|---|---|
| a class, its `attributes` and `slots` (with `slot_usage`) | a thing and its facts; `is_a` and `mixins` are flattened in, and said |
| a slot whose range is a type (`string`, `integer`, ...) or an enum | a fact, typed, or an `enum` |
| a slot whose range is a class | a link, many-to-one; `multivalued` asks |
| `required` | a required fact |
| `minimum_value`, `maximum_value` | an aggregate invariant |
| `pattern`, `rules`, `any_of` and other conditions | a question each |

**SHACL** (Turtle, read with rdflib: `pip install 'toprope[ontology]'`):

| The shapes | The draft |
|---|---|
| a `sh:NodeShape` with `sh:targetClass` | a thing |
| a property shape with a `sh:datatype`, or `sh:in` | a fact, typed, or an `enum` |
| a property shape with `sh:class` | a link (`sh:maxCount 1`: many-to-one; otherwise it asks) |
| `sh:minCount` of 1 or more | a required fact |
| `sh:minInclusive`, `sh:maxInclusive`, `sh:minExclusive`, `sh:maxExclusive` | an aggregate invariant |
| `sh:pattern`, `sh:sparql`, `sh:or`, `sh:and`, `sh:not` and the rest | a question each |
"""
from __future__ import annotations

from typing import Any

import yaml

from ...errors import fixed
from . import Candidate, Extraction, Profile, a_, mapping, pascal, put, snake, stages

TYPES = {"string": "string", "str": "string", "uri": "string", "uriorcurie": "string", "ncname": "string",
         "integer": "integer", "int": "integer", "float": "number", "double": "number", "decimal": "number",
         "boolean": "boolean", "bool": "boolean", "date": "datetime", "datetime": "datetime", "time": "string"}
CHECKED = {"range", "required", "multivalued", "minimum_value", "maximum_value", "description", "title",
           "identifier", "slot_uri", "aliases", "examples", "comments", "see_also", "domain_of", "name", "key"}


def _invariant(obj: str, prop: str, op: str, v: Any, here: str) -> Candidate:
    word = {">=": "at-least", "<=": "at-most", ">": "above", "<": "below"}[op]
    return Candidate(f"invariants.{snake(obj)}-{prop.replace('_', '-')}-{word}", {
        "on": obj, "scope": "aggregate", "check": f"target.{prop} == null or target.{prop} {op} {v}",
        "reason": f"{prop} must be {op} {v}."}, here)


def _stages(out: Extraction, obj: str, props: dict[str, Any], profile: Profile, here: str) -> None:
    """An enum named as a stage field (`status`, `state`, `stage`, or the profile's) gives the thing
    its stages, as the other importers do; the matrix waits for the actions."""
    field = next((p for p in props if p in profile.stage_fields and "enum" in props[p]), None)
    if field:
        stages(out, obj, field, props[field]["enum"], here)


def _actions_question(out: Extraction, objects: dict[str, str]) -> None:
    for obj, here in objects.items():
        out.ask(f"Which actions create {a_(obj)}, or change it, and in which stages? The schema says what there is, "
                "not what can be done to it.", "actions", ["actions", f"transitions.{obj}"], [here])


class LinkMLExtractor:
    kind = "linkml"

    def extract(self, raw, profile: Profile) -> Extraction:
        ref, out = raw.ref, Extraction()
        doc = mapping(yaml.safe_load(raw.data) or {}, ref, "a LinkML schema")
        classes, slots, enums = (doc.get("classes") or {}), (doc.get("slots") or {}), (doc.get("enums") or {})
        objects: dict[str, str] = {}

        def all_slots(cname: str, seen: frozenset[str] = frozenset()) -> dict[str, dict[str, Any]]:
            c = classes.get(cname) or {}
            got: dict[str, dict[str, Any]] = {}
            for parent in [c.get("is_a"), *(c.get("mixins") or [])]:
                if parent and parent not in seen:
                    got.update(all_slots(parent, seen | {cname}))
            for s in c.get("slots") or []:
                got[s] = dict(slots.get(s) or {})
            for s, spec in (c.get("attributes") or {}).items():
                got[s] = dict(spec or {})
            for s, spec in (c.get("slot_usage") or {}).items():
                got[s] = {**got.get(s, {}), **(spec or {})}
            return got

        for cname, c in classes.items():
            c = c or {}
            if c.get("abstract") or c.get("mixin"):
                continue
            obj, here = pascal(profile.name(cname)), f"{ref}#/classes/{cname}"
            objects[obj] = here
            props: dict[str, Any] = {}
            for sname, spec in all_slots(cname).items():
                prop, rng, where = snake(sname), spec.get("range") or doc.get("default_range") or "string", f"{here}/{sname}"
                if spec.get("identifier") or spec.get("key"):
                    continue                                          # the thing's id
                optional = not spec.get("required", False)
                if rng in classes:
                    if spec.get("multivalued"):
                        out.ask(f"{cname}.{sname} holds many {rng}: which side holds the link, and how many on each "
                                "side?", "link", [f"links.{prop}"], [where])
                    else:
                        out.candidates.append(Candidate(f"links.{prop}", {"from": obj, "to": pascal(profile.name(rng)),
                                                                          "cardinality": "many-to-one",
                                                                          "required": not optional}, where))
                    continue
                if spec.get("multivalued"):
                    out.ask(f"{cname}.{sname} is a list, which a declaration does not hold as a fact: which thing "
                            "holds each item, if any?", "nested", [f"objects.{obj}.properties.{prop}"], [where])
                    continue
                if rng in enums:
                    values = list(((enums[rng] or {}).get("permissible_values") or {}).keys())
                    put(props, prop, {"enum": [str(v) for v in values], "optional": optional}, out, where,
                        f"objects.{obj}.properties")
                elif rng in TYPES:
                    put(props, prop, {"type": TYPES[rng], "optional": optional}, out, where, f"objects.{obj}.properties")
                else:
                    out.ask(f"{cname}.{sname} has the range {rng}, which this importer does not know: what type is "
                            "it?", "type", [f"objects.{obj}.properties.{prop}"], [where])
                    continue
                for key, op in (("minimum_value", ">="), ("maximum_value", "<=")):
                    if isinstance(spec.get(key), (int, float)) and not isinstance(spec.get(key), bool):
                        out.candidates.append(_invariant(obj, prop, op, spec[key], where))
                for key in sorted(set(spec) - CHECKED):
                    out.ask(f"{cname}.{sname} has `{key}`, which the draft cannot say: what must hold?", "condition",
                            [f"invariants"], [where])
            out.candidates.append(Candidate(f"objects.{obj}", {"description": str(c.get("description") or f"{a_(obj).capitalize()}."),
                                                               "properties": props}, here))
            _stages(out, obj, props, profile, here)
            if c.get("is_a") or c.get("mixins"):
                out.ask(f"{cname} inherits from {', '.join([c.get('is_a')] + list(c.get('mixins') or []) if c.get('is_a') else c.get('mixins'))}; "
                        "a declaration has no hierarchy, so the inherited facts were copied in. Is that right?",
                        "hierarchy", [f"objects.{obj}"], [here])
            for i, _ in enumerate(c.get("rules") or []):
                out.ask(f"{cname} has a rule (pre- and postconditions on its slots): write it as an invariant, "
                        "`not (pre) or (post)`.", "rule", ["invariants"], [f"{here}/rules/{i}"])
        _actions_question(out, objects)
        return out


SH = "http://www.w3.org/ns/shacl#"
XSD = {"string": "string", "normalizedString": "string", "anyURI": "string", "integer": "integer", "int": "integer",
       "long": "integer", "short": "integer", "nonNegativeInteger": "integer", "positiveInteger": "integer",
       "decimal": "number", "double": "number", "float": "number", "boolean": "boolean",
       "date": "datetime", "dateTime": "datetime"}
SH_CHECKED = {"path", "datatype", "class", "in", "minCount", "maxCount", "minInclusive", "maxInclusive",
              "minExclusive", "maxExclusive", "name", "description", "order", "group", "nodeKind", "severity", "message"}


class ShaclExtractor:
    kind = "shacl"

    def extract(self, raw, profile: Profile) -> Extraction:
        try:
            import rdflib
            from rdflib.collection import Collection
        except ImportError:
            raise ValueError(fixed("reading SHACL needs rdflib", "install it: `pip install 'toprope[ontology]'`")) from None
        ref, out, sh = raw.ref, Extraction(), rdflib.Namespace(SH)
        g = rdflib.Graph()
        try:
            g.parse(data=raw.data.decode(), format=profile.options.get("rdf_format", "turtle"))
        except Exception as e:                                      # noqa: BLE001 - rdflib raises many kinds
            raise ValueError(fixed(f"{ref} is not RDF this importer can read ({type(e).__name__}: {e})",
                                   "give SHACL in Turtle, or set `rdf_format` in the profile's options")) from None

        def local(u: Any) -> str:
            s = str(u)
            return s.rsplit("#", 1)[-1].rsplit("/", 1)[-1]

        objects: dict[str, str] = {}
        targets = {s: g.value(s, sh.targetClass) for s in g.subjects(rdflib.RDF.type, sh.NodeShape)}
        cls_obj = {c: pascal(profile.name(local(c))) for c in targets.values() if c is not None}
        for shape, cls in sorted(targets.items(), key=lambda x: str(x[0])):
            if cls is None:
                out.ask(f"The shape {local(shape)} names no sh:targetClass: which thing does it describe?", "target",
                        ["objects"], [f"{ref}#{local(shape)}"])
                continue
            obj, here = cls_obj[cls], f"{ref}#{local(shape)}"
            objects[obj] = here
            props: dict[str, Any] = {}
            for ps in g.objects(shape, sh.property):
                path = g.value(ps, sh.path)
                if path is None or isinstance(path, rdflib.BNode):
                    out.ask(f"{local(shape)} has a property shape with a complex sh:path: what fact is it?", "path",
                            [f"objects.{obj}.properties"], [here])
                    continue
                prop, where = snake(local(path)), f"{here}/{local(path)}"
                n = lambda p: g.value(ps, p)                        # noqa: E731
                required = (n(sh.minCount) is not None and int(n(sh.minCount)) >= 1)
                if n(sh["class"]) is not None:
                    if n(sh.maxCount) is not None and int(n(sh.maxCount)) == 1:
                        to = cls_obj.get(n(sh["class"]), pascal(local(n(sh["class"]))))
                        out.candidates.append(Candidate(f"links.{prop}", {"from": obj, "to": to, "cardinality": "many-to-one",
                                                                          "required": required}, where))
                    else:
                        out.ask(f"{local(shape)}.{local(path)} may point at many {local(n(sh['class']))}: which side "
                                "holds the link, and how many on each side?", "link", [f"links.{prop}"], [where])
                    continue
                if n(sh["in"]) is not None:
                    values = [str(v) for v in Collection(g, n(sh["in"]))]
                    put(props, prop, {"enum": values, "optional": not required}, out, where, f"objects.{obj}.properties")
                elif n(sh.datatype) is not None and local(n(sh.datatype)) in XSD:
                    put(props, prop, {"type": XSD[local(n(sh.datatype))], "optional": not required}, out, where,
                        f"objects.{obj}.properties")
                else:
                    out.ask(f"{local(shape)}.{local(path)} has no datatype this importer knows: what type is it?",
                            "type", [f"objects.{obj}.properties.{prop}"], [where])
                    continue
                for p, op in ((sh.minInclusive, ">="), (sh.maxInclusive, "<="), (sh.minExclusive, ">"),
                              (sh.maxExclusive, "<")):
                    v = n(p)
                    if v is not None and isinstance(v.toPython(), (int, float)) and not isinstance(v.toPython(), bool):
                        out.candidates.append(_invariant(obj, prop, op, v.toPython(), where))
                for pred in sorted({local(p) for p, _ in g.predicate_objects(ps) if str(p).startswith(SH)} - SH_CHECKED):
                    out.ask(f"{local(shape)}.{local(path)} has sh:{pred}, which the draft cannot say: what must hold?",
                            "condition", ["invariants"], [where])
            for pred in sorted({local(p) for p, _ in g.predicate_objects(shape) if str(p).startswith(SH)}
                               - {"targetClass", "property", "name", "description", "closed", "ignoredProperties"}):
                out.ask(f"{local(shape)} has sh:{pred}, which the draft cannot say: what must hold?", "condition",
                        ["invariants"], [here])
            out.candidates.append(Candidate(f"objects.{obj}", {
                "description": str(g.value(shape, sh.description) or g.value(cls, rdflib.RDFS.comment) or f"{a_(obj).capitalize()}."),
                "properties": props}, here))
            _stages(out, obj, props, profile, here)
        _actions_question(out, objects)
        return out


__all__ = ["LinkMLExtractor", "ShaclExtractor"]
