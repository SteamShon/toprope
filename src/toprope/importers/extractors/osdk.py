"""An ontology platform's metadata → a proposed draft (ADR-0064 §3.3).

It reads the shape of the OSDK's `OntologyFullMetadata` (`@osdk/foundry.ontologies` 2.89.0,
Apache-2.0), which several platforms expose or emit. What it says, and what becomes a question:

| The metadata | The draft |
|---|---|
| object type, its properties (scalar types) | `objects`, `properties`; the primary key is the object's id |
| a property that is not a scalar (struct, array, geo, media, ...) | a question |
| link type sides | `links`, with their cardinality |
| action type, its parameters | `actions`, `params` (an object parameter is a `ref`) |
| a parameter's allowed values: one of a list, a range | an `enum`; a precondition |
| a rule that creates an object, or modifies the object a parameter names | `creates`, or `target`; `set` effects from the arguments that are parameters or static values |
| other rules (delete, links, functions, interfaces, scenarios), other arguments | a question each |
| submission criteria | **not in the metadata**: a question for each action, "what must hold before it" |
| who may take an action | not in the metadata: a question |
| stages | not in the metadata: a question for each object |
| interfaces, query types, shared properties, value types | left out, said once |

A field the extractor does not know is refused by name, so nothing is dropped silently. With the
profile option `unknown_fields: ask`, each one becomes a question instead.
"""
from __future__ import annotations

import json
from typing import Any

from ...errors import fixed
from . import Candidate, Extraction, Profile, a_, mapping, pascal, put, snake

SHAPE = "@osdk/foundry.ontologies 2.89.0"
SCALAR = {"string": "string", "integer": "integer", "long": "integer", "short": "integer", "byte": "integer",
          "double": "number", "float": "number", "decimal": "number", "boolean": "boolean",
          "date": "datetime", "timestamp": "datetime"}
KNOWN = {
    "metadata": {"ontology", "objectTypes", "actionTypes", "actionTypesFullMetadata", "queryTypes", "interfaceTypes",
                 "sharedPropertyTypes", "branch", "valueTypes"},
    "objectTypeFull": {"objectType", "linkTypes", "implementsInterfaces", "implementsInterfaces2",
                       "sharedPropertyTypeMapping"},
    "objectType": {"apiName", "displayName", "status", "description", "pluralDisplayName", "icon", "primaryKey",
                   "properties", "rid", "titleProperty", "visibility", "aliases", "datasources"},
    "property": {"description", "displayName", "dataType", "rid", "status", "visibility", "valueTypeApiName",
                 "valueFormatting", "typeClasses", "dataConstraints"},
    "linkSide": {"apiName", "displayName", "status", "objectTypeApiName", "cardinality", "foreignKeyPropertyApiName",
                 "linkTypeRid"},
    "actionType": {"apiName", "description", "displayName", "status", "parameters", "rid", "operations",
                   "toolDescription", "returnType"},
    "actionFull": {"actionType", "fullLogicRules"},
    "parameter": {"displayName", "description", "dataType", "required", "typeClasses", "validation"},
}


class OsdkExtractor:
    kind = "osdk"

    def extract(self, raw, profile: Profile) -> Extraction:
        ref, out = raw.ref, Extraction()
        try:
            doc = mapping(json.loads(raw.data), ref, "an ontology's full metadata (JSON)")
        except json.JSONDecodeError as e:
            raise ValueError(fixed(f"{ref} is not JSON ({e})", "give the ontology's full metadata as a JSON file")) from None
        self.unknown: list[str] = []
        self._known("metadata", doc, "")
        objects = self._objects(doc, ref, out, profile)
        self._actions(doc, ref, out, profile, objects)
        left = [k for k in ("interfaceTypes", "queryTypes", "sharedPropertyTypes", "valueTypes") if doc.get(k)]
        if left:
            out.ask(f"The ontology also has {', '.join(left)}. A declaration has no place for them, so they were left "
                    "out: say what any of them must keep true, and it can be written as a rule.", "left-out",
                    [], [f"{ref}#/{k}" for k in left])
        if self.unknown:
            if profile.options.get("unknown_fields") == "ask":
                for u in self.unknown:
                    out.ask(f"{u} is a field this importer does not know ({SHAPE}); what does it mean here?",
                            "unknown-field", [], [f"{ref}#{u}"])
            else:
                raise ValueError(fixed(
                    f"{ref} has field(s) the osdk importer does not know ({SHAPE}): {', '.join(self.unknown[:10])}",
                    "set `unknown_fields: ask` in the profile's options to turn each into a question, or update the "
                    "importer to the newer shape"))
        return out

    def _known(self, kind: str, d: Any, where: str) -> None:
        if isinstance(d, dict):
            self.unknown += [f"{where}/{k}" for k in d if k not in KNOWN[kind]]

    def _objects(self, doc: dict[str, Any], ref: str, out: Extraction, profile: Profile) -> dict[str, dict[str, Any]]:
        objects: dict[str, dict[str, Any]] = {}       # api name -> {name, pk, links}
        fks = {(api, side.get("foreignKeyPropertyApiName")) for api, full in (doc.get("objectTypes") or {}).items()
               for side in (full or {}).get("linkTypes") or [] if side.get("foreignKeyPropertyApiName")}
        for api, full in (doc.get("objectTypes") or {}).items():
            here = f"{ref}#/objectTypes/{api}"
            self._known("objectTypeFull", full, f"/objectTypes/{api}")
            ot = (full or {}).get("objectType") or {}
            self._known("objectType", ot, f"/objectTypes/{api}/objectType")
            name = pascal(profile.name(api))
            pk = ot.get("primaryKey")
            props: dict[str, Any] = {}
            for p, spec in (ot.get("properties") or {}).items():
                self._known("property", spec, f"/objectTypes/{api}/objectType/properties/{p}")
                if p == pk or (api, p) in fks:          # the id, or a link's foreign key: the link holds it
                    continue
                t = ((spec or {}).get("dataType") or {}).get("type")
                if t in SCALAR:
                    nullable = ((spec.get("dataConstraints") or {}).get("nullability")) != "NOT_NULLABLE"
                    put(props, snake(p), {"type": SCALAR[t], "optional": nullable}, out, here,
                        f"objects.{name}.properties")
                else:
                    out.ask(f"{api}.{p} is {a_(t or 'non-scalar')} value, which a declaration does not hold as a fact: "
                            "which rule, if any, reads it?", "nested", [f"objects.{name}.properties.{snake(p)}"],
                            [f"{here}/objectType/properties/{p}"])
            out.candidates.append(Candidate(f"objects.{name}", {
                "description": str(ot.get("description") or ot.get("displayName") or f"{a_(name)}."),
                "properties": props}, here))
            objects[api] = {"name": name, "pk": pk, "here": here, "links": {}}
            out.ask(f"Which property of {a_(name)} is its stage, and which actions may move it from each stage to "
                    "which? The metadata has no states, so the draft has no transition matrix.", "stages",
                    [f"transitions.{name}"], [here])
        seen: set[frozenset[str]] = set()
        sides = [(api, i, side) for api, full in (doc.get("objectTypes") or {}).items()
                 for i, side in enumerate((full or {}).get("linkTypes") or [])]
        sides.sort(key=lambda x: x[2].get("cardinality") != "ONE")      # a link is held by the side that names one
        names: set[str] = set()
        for api, i, side in sides:
            self._known("linkSide", side, f"/objectTypes/{api}/linkTypes/{i}")
            other = side.get("objectTypeApiName")
            if api not in objects or other not in objects:
                continue
            back = next((s for s in (doc["objectTypes"][other] or {}).get("linkTypes") or []
                         if s.get("objectTypeApiName") == api), None)
            pair = (side.get("linkTypeRid") or "", frozenset((api, other)))     # one link, seen from both sides
            if pair in seen:
                continue
            seen.add(pair)
            one, back_one = side.get("cardinality") == "ONE", (back or {}).get("cardinality") == "ONE"
            card = {(True, True): "one-to-one", (True, False): "many-to-one",
                    (False, True): "one-to-many", (False, False): "many-to-many"}[(one, back_one)]
            lname = snake(side.get("apiName") or other)
            lname = lname if lname not in names else f"{snake(objects[api]['name'])}_{lname}"
            names.add(lname)
            objects[api]["links"][side.get("apiName")] = lname
            out.candidates.append(Candidate(
                f"links.{lname}",
                {"from": objects[api]["name"], "to": objects[other]["name"], "cardinality": card},
                f"{objects[api]['here']}/linkTypes/{i}"))
        return objects

    def _actions(self, doc: dict[str, Any], ref: str, out: Extraction, profile: Profile,
                 objects: dict[str, dict[str, Any]]) -> None:
        full = doc.get("actionTypesFullMetadata") or {}
        for api, at in (doc.get("actionTypes") or {}).items():
            here = f"{ref}#/actionTypes/{api}"
            self._known("actionType", at, f"/actionTypes/{api}")
            if api in full:
                self._known("actionFull", full[api], f"/actionTypesFullMetadata/{api}")
            name = snake(profile.name(api))
            desc = str(at.get("description") or at.get("displayName") or name.replace("_", " ")).strip()
            params: dict[str, Any] = {}
            pre: list[dict[str, Any]] = []
            object_params: dict[str, str] = {}        # parameter -> object api name
            for pid, p in (at.get("parameters") or {}).items():
                self._known("parameter", p, f"/actionTypes/{api}/parameters/{pid}")
                key, t = snake(pid), (p.get("dataType") or {})
                optional = not p.get("required", False)
                allowed = (((p.get("validation") or {}).get("defaultValidation") or {}).get("allowedValues")) or {}
                if t.get("type") == "object":
                    obj = t.get("objectTypeApiName") or t.get("objectApiName")
                    object_params[pid] = obj
                    if obj in objects:
                        params[key] = {"ref": objects[obj]["name"], "optional": optional}
                    continue
                if t.get("type") in SCALAR:
                    if allowed.get("type") == "oneOf" and not allowed.get("otherValuesAllowed") and t.get("type") == "string":
                        params[key] = {"enum": [str(o.get("value")) for o in allowed.get("options") or []],
                                       "optional": optional}
                    else:
                        params[key] = {"type": SCALAR[t["type"]], "optional": optional}
                    if allowed.get("type") == "range":
                        bounds = [f"params.{key} {op} {v['value']}" for k, op in (("gt", ">"), ("gte", ">="),
                                  ("lt", "<"), ("lte", "<=")) if isinstance(v := allowed.get(k), dict)
                                  and v.get("type") == "static" and isinstance(v.get("value"), (int, float))]
                        if bounds:
                            pre.append({"id": f"{key.replace('_', '-')}-in-range", "check": " and ".join(bounds),
                                        "reason": f"{key} is out of the range the ontology allows."})
                    continue
                out.ask(f"{api}'s parameter {pid} is a {t.get('type')} value, which a declaration does not take: "
                        "which param, if any, stands for it?", "param", [f"actions.{name}.params.{key}"],
                        [f"{here}/parameters/{pid}"])
            action: dict[str, Any] = {"description": desc, "actor": list(profile.roles), "params": params}
            if pre:
                action["preconditions"] = pre
            self._logic(api, name, here, full.get(api, {}).get("fullLogicRules"), at.get("operations") or [],
                        action, object_params, objects, out)
            if "target" not in action and "creates" not in action:
                out.ask(f"Which object does {name} act on? Its rules name none a declaration can hold, so it was "
                        "left out.", "target", [f"actions.{name}"], [here])
                continue
            out.candidates.append(Candidate(f"actions.{name}", action, here))
            out.ask(f"What must hold before {name} ({desc.rstrip('.')})? The metadata does not carry its submission "
                    "criteria: give each as a precondition, or say there are none.", "precondition",
                    [f"actions.{name}.preconditions"], [here])
            if profile.roles == ["unassigned"]:          # the default: nobody has said who
                out.ask(f"Who may {desc.rstrip('.').lower()} ({name})? The metadata does not say.", "actor",
                        [f"actions.{name}.actor"], [here])

    def _logic(self, api: str, name: str, here: str, rules: Any, operations: list[dict[str, Any]],
               action: dict[str, Any], object_params: dict[str, str], objects: dict[str, dict[str, Any]],
               out: Extraction) -> None:
        if rules:
            for i, r in enumerate(rules):
                kind, where = r.get("type"), f"{here}/fullLogicRules/{i}"
                if kind == "createObject" and r.get("objectTypeApiName") in objects and "target" not in action:
                    action["creates"] = objects[r["objectTypeApiName"]]["name"]
                    self._sets(r, action, where, out, name)
                elif kind == "modifyObject" and r.get("objectToModify") in object_params \
                        and object_params[r["objectToModify"]] in objects and "creates" not in action \
                        and action.get("target") in (None, objects[object_params[r["objectToModify"]]]["name"]):
                    action["target"] = objects[object_params[r["objectToModify"]]]["name"]
                    action["params"].pop(snake(r["objectToModify"]), None)
                    self._sets(r, action, where, out, name)
                elif kind == "createLink" and self._link(r, action, object_params, objects):
                    pass
                else:
                    out.ask(f"{api} has a {kind} rule, which the draft cannot say: what does it change, and what "
                            "must stay true after it?", "rule", [f"actions.{name}.effects"], [where])
            return
        for i, op in enumerate(operations):           # the summary only: which types, not which fields
            kind, obj, where = op.get("type"), op.get("objectTypeApiName"), f"{here}/operations/{i}"
            if kind == "createObject" and obj in objects and "target" not in action:
                action["creates"] = objects[obj]["name"]
            elif kind == "modifyObject" and obj in objects and "creates" not in action:
                action["target"] = objects[obj]["name"]
            else:
                out.ask(f"{api} has a {kind} rule, which the draft cannot say: what does it change?", "rule",
                        [f"actions.{name}.effects"], [where])
        if operations:
            out.ask(f"Which fields does {name} set, and to what? The summary metadata names only the object types; "
                    "the full metadata (`actionTypesFullMetadata`) names the fields.", "effects",
                    [f"actions.{name}.effects"], [here])

    def _link(self, r: dict[str, Any], action: dict[str, Any], object_params: dict[str, str],
              objects: dict[str, dict[str, Any]]) -> bool:
        """A link from the object the action acts on (or makes) to an object a parameter names:
        `set: {target.<link>: params.<p>}`."""
        own = action.get("target") or action.get("creates")
        api = next((a for a, o in objects.items() if o["name"] == own), None)
        link = objects[api]["links"].get(r.get("linkTypeApiName")) if api else None
        to, frm = r.get("targetObject"), r.get("sourceObject")
        if link is None or to not in object_params or frm in object_params:
            return False
        action.setdefault("effects", []).append({"set": {f"target.{link}": f"params.{snake(to)}"}})
        return True

    def _sets(self, rule: dict[str, Any], action: dict[str, Any], where: str, out: Extraction, name: str) -> None:
        sets: dict[str, str] = {}
        for prop, arg in (rule.get("propertyArguments") or {}).items():
            t = (arg or {}).get("type")
            if t == "parameterId" and snake(arg.get("parameterId", "")) in action["params"]:
                sets[f"target.{snake(prop)}"] = f"params.{snake(arg['parameterId'])}"
            elif t == "staticValue" and isinstance(arg.get("value"), (str, int, float, bool)):
                v = arg["value"]
                sets[f"target.{snake(prop)}"] = json.dumps(v).replace('"', "'") if isinstance(v, str) else \
                    str(v).lower() if isinstance(v, bool) else str(v)
            else:
                out.ask(f"{name} sets {prop} from a {t} value, which the draft cannot say: what should it be?",
                        "effect", [f"actions.{name}.effects"], [f"{where}/propertyArguments/{prop}"])
        if sets:
            action.setdefault("effects", []).append({"set": sets})


__all__ = ["OsdkExtractor", "SHAPE"]
