"""A base representation read by `toprope-shell` (ADR-0068 §3, ADR-0008's second layer).

The first slice reads `views` (`list`: columns, sort, group_by; `detail`: sections, actions) and
`forms` (fields, confirm). Every name it uses must be in the domain interface; a broken one stops
the shell before it serves anything. What it does not read yet (a board, a section's component,
aliases, a host overlay) is reported in `not_used`, never silently ignored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..decl.models import Domain
from ..errors import fixed

# Installed: shipped in the wheel (pyproject's force-include). In a checkout: the repository's.
SCHEMAS = (Path(__file__).resolve().parents[1] / "schema" / "representation.v1.schema.json",
           Path(__file__).resolve().parents[3] / "schema" / "representation.v1.schema.json")


class RepresentationError(ValueError):
    """A representation the shell cannot use; the message names the fix."""


@dataclass
class ListView:
    columns: list[str] | None = None
    sort: str | None = None              # a field; `-field` sorts descending
    group_by: str | None = None


@dataclass
class DetailView:
    sections: list[tuple[str, list[str]]] | None = None
    actions: list[str] | None = None     # which actions appear, in this order


@dataclass
class Form:
    fields: list[str] | None = None      # params in this order; the others follow
    confirm: str | None = None           # a box the person ticks before the form is sent


@dataclass
class Representation:
    name: str
    lists: dict[str, ListView] = field(default_factory=dict)
    details: dict[str, DetailView] = field(default_factory=dict)
    forms: dict[str, Form] = field(default_factory=dict)
    not_used: list[str] = field(default_factory=list)


def _schema() -> dict[str, Any]:
    for p in SCHEMAS:
        if p.exists():
            return json.loads(p.read_text())
    raise RepresentationError(fixed("the representation schema is not installed with toprope",
                                    "reinstall toprope from its wheel, which ships schema/representation.v1.schema.json"))


def _names(spec: Any) -> list[str]:
    """A list as a base gives it: plain, or `{replace: [...]}` (there is nothing under a base)."""
    return list(spec["replace"]) if isinstance(spec, dict) else list(spec)


def load_representation(d: Domain, body: dict[str, Any], where: str = "the representation") -> Representation:
    """Check `body` against the schema and `d`'s interface, and return what the shell uses."""
    def bad(what: str, fix: str) -> RepresentationError:
        return RepresentationError(fixed(f"{where}: {what}", fix))

    if not isinstance(body, dict):
        raise bad("is not a mapping", "write a representation file: `representation`, `version`, `targets`, `views`, `forms`")
    if "overlay" in body:
        raise bad("is a host overlay; the shell's first slice reads a base representation only (ADR-0068 §3)",
                  "pass the base representation the overlay extends")
    import jsonschema
    schema = _schema()
    base = next((b for b in schema.get("oneOf", []) if "representation" in b.get("properties", {})), schema)
    errs = sorted(jsonschema.Draft202012Validator(base).iter_errors(body), key=lambda e: list(e.path))
    if errs:
        e = errs[0]
        raise bad(f"{'.'.join(str(p) for p in e.path) or 'top level'}: {e.message}",
                  "fix it to match schema/representation.v1.schema.json")
    target = body["targets"]["domain"]
    if target != d.domain:
        raise bad(f"targets the domain {target!r}, not {d.domain!r}",
                  f"set `targets.domain: {d.domain}`, or pass the representation written for {target}")
    rep = Representation(body["representation"])
    rep.not_used.append(f"targets.interface ({body['targets']['interface']}): the interface has no released "
                        "version to compare with yet; every name is checked against the interface instead")

    def fields_of(obj: str) -> set[str]:
        return {"id"} | set(d.objects[obj].properties) | {n for n, l in d.links.items() if l.from_ == obj}

    def known(obj: str, names: list[str], what: str) -> None:
        for n in names:
            if n not in fields_of(obj):
                raise bad(f"{what} names {n!r}, which {obj} does not have",
                          f"use one of {', '.join(sorted(fields_of(obj)))}")

    for obj, view in (body.get("views") or {}).items():
        if obj not in d.objects:
            raise bad(f"views.{obj}: no object type {obj}", f"use one of {', '.join(d.objects)}")
        if "list" in view:
            lv = view["list"]
            lst = ListView(_names(lv["columns"]) if "columns" in lv else None, lv.get("sort"), lv.get("group_by"))
            known(obj, lst.columns or [], f"views.{obj}.list.columns")
            known(obj, [x for x in (lst.group_by, (lst.sort or "").lstrip("-") or None) if x],
                  f"views.{obj}.list.sort/group_by")
            rep.lists[obj] = lst
        if "detail" in view:
            dv = view["detail"]
            det = DetailView()
            if "sections" in dv:
                det.sections = []
                for s in _names(dv["sections"]):
                    known(obj, s.get("fields") or [], f"views.{obj}.detail.sections[{s['title']}]")
                    det.sections.append((s["title"], list(s.get("fields") or [])))
                    if "component" in s:
                        rep.not_used.append(f"views.{obj}.detail.sections[{s['title']}].component "
                                            "(host components come with A2UI, ADR-0017)")
            if "actions" in dv:
                det.actions = _names(dv["actions"])
                for a in det.actions:
                    if a not in d.actions or d.actions[a].target != obj:
                        on = [n for n, x in d.actions.items() if x.target == obj]
                        raise bad(f"views.{obj}.detail.actions names {a!r}, which does not act on a {obj}",
                                  f"use one of {', '.join(on) or '(none: no action acts on it)'}")
            rep.details[obj] = det
        if "board" in view:
            rep.not_used.append(f"views.{obj}.board (board views are not in the first slice, ADR-0068 §5)")
    for name, f in (body.get("forms") or {}).items():
        if name not in d.actions:
            raise bad(f"forms.{name}: no action {name}", f"use one of {', '.join(d.actions)}")
        for p in f.get("fields") or []:
            if p not in d.actions[name].params:
                raise bad(f"forms.{name}.fields names {p!r}, which is not a param of {name}",
                          f"use one of {', '.join(d.actions[name].params) or '(none: it takes no params)'}")
        rep.forms[name] = Form(f.get("fields"), f.get("confirm"))
    if body.get("aliases"):
        rep.not_used.append("aliases (translated labels come later, ADR-0068 §5)")
    return rep


def find_representation(d: Domain, folder: Path) -> Path | None:
    """The base representation next to a declaration, if there is one. More than one is an error:
    the shell would have to guess."""
    from ..commits import CommitStore
    found = [p for p in CommitStore.representations_for(d.domain, folder)
             if "overlay" not in (_load(p) or {})]
    if len(found) > 1:
        raise RepresentationError(fixed(f"{len(found)} representations target {d.domain} next to the declaration: "
                                        + ", ".join(p.name for p in found), "choose one with --representation"))
    return found[0] if found else None


def _load(p: Path) -> Any:
    from ..decl import load_yaml
    return load_yaml(p.read_text())


def read_representation(d: Domain, path: Path) -> Representation:
    try:
        body = _load(path)
    except Exception as e:
        raise RepresentationError(fixed(f"cannot read {path.name}: {e}", "fix its YAML")) from None
    return load_representation(d, body, path.name)
