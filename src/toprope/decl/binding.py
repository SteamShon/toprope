"""A company's binding on a shared domain (ADR-0071 §1).

A binding names the layer it fills (`for: <name>@<major>`, `from: <file>`, as a policy does) and
only *names*: which team holds a role, which system an action runs in, which source an observed
fact is read from. It adds no precondition, effect, state or rule, so it can loosen nothing, and a
reorganization or a migration changes the binding, not the rules. Every key must name something
the layer below declares; every value is the company's own name, opaque to Toprope.

A binding is the top layer: it builds on a domain or a policy, and nothing builds on it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, ValidationError, model_validator

from ..errors import fixed
from .models import Ident, Strict
from .policy import Coordinate, is_policy, plain
from .yamlio import load_yaml

BINDING_DOC = "write it as docs/domain-schema.md, \"A company's binding on a domain\", shows"
Names = dict[str, str]          # the company's own names: {team: …}, {system: …}, {source: …}


class Binding(Strict):
    """Who and where, for one company, on the layer below."""

    binding: Ident
    version: Annotated[int, Field(ge=1)] = 1
    for_: Coordinate = Field(alias="for")
    from_: str = Field(alias="from")
    description: str | None = None
    roles: dict[str, Names] = Field(default_factory=dict)        # across: who
    actions: dict[str, Names] = Field(default_factory=dict)      # across: where
    observed: dict[str, Names] = Field(default_factory=dict)     # across: from which source, `Object.property`
    runs_on: dict[str, list[str]] = Field(default_factory=dict)  # down: an action or an object -> running parts (§2)

    @model_validator(mode="before")
    @classmethod
    def _only_names(cls, v: Any) -> Any:
        if isinstance(v, dict):
            rules = sorted(k for k in v if k in _RULES)
            if rules:
                raise ValueError(fixed(
                    f"a binding cannot declare {', '.join(f'`{k}`' for k in rules)}: a binding only names who "
                    "and where (ADR-0071 §1)",
                    "put a rule that narrows in a policy, or a change to the shared rules in the domain"))
        return v


_RULES = {"preconditions", "invariants", "rules", "settings", "objects", "transitions", "effects", "world",
          "scenarios", "policy", "domain", "links", "handoffs", "reservations", "timers", "reactions",
          "operations", "functions", "external", "approval", "builds_on"}


def carried_by(b: Binding) -> dict[str, list[str]]:
    """`runs_on` the other way: each running part, and the logical units it carries (ADR-0071 §2).
    The mapping is many-to-many: a unit may run on several parts, and a part carry several units."""
    out: dict[str, list[str]] = {}
    for unit, parts in b.runs_on.items():
        for part in parts:
            out.setdefault(part, []).append(unit)
    return out


def is_binding(raw: Any) -> bool:
    return isinstance(raw, dict) and "binding" in raw


def coordinate(raw: dict[str, Any]) -> tuple[str, int]:
    """The `name@version` a declaration's raw mapping is: a policy's, or a domain's."""
    if is_policy(raw):
        return str(raw.get("policy")), int(raw.get("version") or 1)
    return str(raw.get("domain")), int(raw.get("version") or 1)


def parse(raw: dict[str, Any]) -> Binding:
    try:
        return Binding.model_validate(raw)
    except ValidationError as e:
        raise ValueError(plain(e, f"binding {raw.get('binding')}", BINDING_DOC)) from None


def below(b: Binding, where: Path) -> tuple[dict[str, Any], Path]:
    """The raw layer a binding builds on, and its directory; it must be the `for` it names."""
    path = (where / b.from_).resolve()
    try:
        raw = load_yaml(path.read_text())
    except OSError as e:
        raise ValueError(fixed(f"binding {b.binding}: cannot read `from: {b.from_}` ({e.strerror})",
                               "point `from` at the domain or policy file it binds, relative to the binding")) from None
    if is_binding(raw):
        raise ValueError(fixed(f"binding {b.binding}: `from: {b.from_}` is another binding",
                               "point `from` at the domain or the policy both bind; a company keeps one binding per layer"))
    name, ver = coordinate(raw)
    want, _, major = b.for_.partition("@")
    if (name, ver) != (want, int(major)):
        raise ValueError(fixed(f"binding {b.binding} is for {b.for_}, but {b.from_} is {name}@{ver}",
                               f"point `from` at {b.for_}'s file, or change `for` to {name}@{ver} after checking the "
                               "binding against that version"))
    return raw, path.parent


def check(b: Binding, raw: dict[str, Any]) -> None:
    """Every key names something the resolved layer below declares (ADR-0071 §1)."""
    name = b.for_
    roles = list(raw.get("roles") or [])
    for r in b.roles:
        if r not in roles:
            raise ValueError(fixed(f"binding {b.binding} names a role `{r}`, which {name} does not declare",
                                   f"use one of its roles: {', '.join(roles) or '(none)'}"))
    actions = sorted(raw.get("actions") or {})
    for a in b.actions:
        if a not in actions:
            raise ValueError(fixed(f"binding {b.binding} names an action `{a}`, which {name} does not declare",
                                   f"use one of its actions: {', '.join(actions) or '(none)'}"))
    observed = sorted(f"{o}.{p}" for o, spec in (raw.get("objects") or {}).items()
                      for p, prop in ((spec or {}).get("properties") or {}).items()
                      if isinstance(prop, dict) and prop.get("observed"))
    objects = sorted(raw.get("objects") or {})
    for unit, parts in b.runs_on.items():
        if unit not in actions and unit not in objects:
            raise ValueError(fixed(f"binding {b.binding}: `runs_on` names `{unit}`, which is neither an action nor an "
                                   f"object of {name}",
                                   f"bind an action ({', '.join(actions) or 'none'}) or an object "
                                   f"({', '.join(objects) or 'none'}); a whole domain is not bound down yet"))
        if not parts:
            raise ValueError(fixed(f"binding {b.binding}: `runs_on.{unit}` lists no running part",
                                   "list the parts that carry it, or leave the unit out"))
    for key in b.observed:
        if key not in observed:
            raise ValueError(fixed(f"binding {b.binding} names `{key}` as observed, but {name} declares no such "
                                   "observed property",
                                   f"use `Object.property` of one it observes: {', '.join(observed) or '(none)'}"))


__all__ = ["BINDING_DOC", "Binding", "below", "carried_by", "check", "coordinate", "is_binding", "parse"]
