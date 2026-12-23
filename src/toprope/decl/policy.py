"""An operator's policy on a shared domain (ADR-0069).

A policy file names the layer it builds on (`for: <name>@<version>`, and `from: <file>`, where
that layer is) and adds only what narrows: preconditions on the domain's actions, invariants on its
objects, and outcome rules. It cannot add or change objects, properties, stages, actions or matrix
cells, so a policy reaches no state the domain could not, and every invariant the domain's checks
proved still holds under it.

A policy may build on another policy, by the same rule, so an agency's policy and then a client's
stack: their additions join, in any order. Loading follows `for` down to the domain and returns one
declaration, which every surface then sees. Each added element carries `source: {kind: policy,
ref: <policy>}`, so a refusal names its layer.
"""
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, StringConstraints, ValidationError, model_validator

from ..errors import fixed
from .models import Ident, Invariant, Precondition, Rule, Strict
from .yamlio import load_yaml

MAX_LAYERS = 16

Coordinate = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_-]*@[1-9][0-9]*$")]


class Policy(Strict):
    """What one operator adds on the layer below."""

    policy: Ident
    version: Annotated[int, Field(ge=1)] = 1
    for_: Coordinate = Field(alias="for")
    from_: str = Field(alias="from")
    description: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)       # a value, or `{min, max}` (ADR-0069 §2)
    preconditions: dict[str, list[Precondition]] = Field(default_factory=dict)
    invariants: list[Invariant] = Field(default_factory=list)
    rules: dict[str, Rule] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _only_narrows(cls, v: Any) -> Any:
        if isinstance(v, dict):
            widening = sorted(k for k in v if k in _DOMAIN_ONLY)
            if widening:
                raise ValueError(fixed(
                    f"a policy cannot declare {', '.join(f'`{k}`' for k in widening)}: a policy only "
                    "narrows the domain it builds on (ADR-0069)",
                    "add preconditions, invariants or rules here, or change the domain itself (its owner "
                    "decides; record the need with `toprope-gaps`)"))
        return v


_DOMAIN_ONLY = {"domain", "objects", "actions", "transitions", "roles", "links", "handoffs", "reservations",
                "timers", "reactions", "operations", "functions", "external", "world", "scenarios",
                "approval", "glossary", "builds_on", "owner", "purpose"}


POLICY_DOC = "write it as docs/domain-schema.md, \"An operator's policy on a domain\", shows"


def plain(e: ValidationError, what: str = "", doc: str = POLICY_DOC) -> str:
    """A validation error as Toprope's own message, once: a message a validator raised (which
    already names its fix) as it is, and a shape error as `<where>: <what is wrong>` with the fix
    `doc`. Never pydantic's wrapper ("1 validation error for …", its input and its link)."""
    ours, shape = [], []
    for err in e.errors():
        cause = (err.get("ctx") or {}).get("error")
        if err.get("type") == "value_error" and cause is not None and "Fix:" in str(cause):
            ours.append(str(cause))
        else:
            where = ".".join(str(x) for x in err.get("loc") or ()) or "(top)"
            shape.append(f"{where}: {err.get('msg')}")
    def named(m: str) -> str:
        return m if not what or m.startswith(what) else f"{what}: {m}"
    return " ".join([named(m) for m in ours] + ([named(fixed("; ".join(shape), doc))] if shape else []))


def is_policy(raw: Any) -> bool:
    return isinstance(raw, dict) and "policy" in raw


def layer(source: Any) -> str | None:
    """The policy an element came from, or None for the domain's own."""
    if source is not None and getattr(source, "kind", None) == "policy":
        return source.ref
    return None


def _mark(el: dict[str, Any], name: str) -> dict[str, Any]:
    return {**el, "source": {"kind": "policy", "ref": name}}


def apply_policy(base: dict[str, Any], p: Policy) -> dict[str, Any]:
    """`base` (a declaration's raw mapping, the domain merged with any layers below) with `p`'s
    additions. Raises ValueError, naming the fix, where `p` does not fit `base`."""
    name, _, ver = p.for_.partition("@")
    below = base.get("_layer") or (base.get("domain"), base.get("version"))
    if (below[0], int(below[1])) != (name, int(ver)):
        raise ValueError(fixed(
            f"policy {p.policy} is for {p.for_}, but {p.from_} is {below[0]}@{below[1]}",
            f"point `from` at {p.for_}'s file, or change `for` to {below[0]}@{below[1]} after checking the "
            "policy against that version"))
    out = {k: v for k, v in base.items() if k != "_layer"}
    actions = dict(out.get("actions") or {})
    for act, pres in p.preconditions.items():
        if act not in actions:
            raise ValueError(fixed(f"policy {p.policy} adds preconditions to `{act}`, which {name} does not declare",
                                   f"use one of {name}'s actions: {', '.join(sorted(actions)) or '(none)'}"))
        a = dict(actions[act])
        have = {x.get("id") for x in a.get("preconditions") or []}
        for pre in pres:
            if pre.id in have:
                raise ValueError(fixed(f"policy {p.policy}: `{act}` already has a precondition `{pre.id}`",
                                       "give the policy's precondition another id"))
        a["preconditions"] = list(a.get("preconditions") or []) + [
            _mark(pre.model_dump(by_alias=True, exclude_none=True, exclude={"source"}), p.policy) for pre in pres]
        actions[act] = a
    out["actions"] = actions
    have = {i.get("id") for i in out.get("invariants") or []}
    for inv in p.invariants:
        if inv.id in have:
            raise ValueError(fixed(f"policy {p.policy}: an invariant `{inv.id}` is already declared below it",
                                   "give the policy's invariant another id"))
    out["invariants"] = list(out.get("invariants") or []) + [
        _mark(i.model_dump(by_alias=True, exclude_none=True, exclude={"source"}), p.policy) for i in p.invariants]
    rules = dict(out.get("rules") or {})
    for rid, r in p.rules.items():
        if rid in rules:
            raise ValueError(fixed(f"policy {p.policy}: a rule `{rid}` is already declared below it",
                                   "give the policy's rule another id"))
        rules[rid] = _mark(r.model_dump(by_alias=True, exclude_none=True, exclude={"source"}), p.policy)
    out["rules"] = rules
    out["_layer"] = (p.policy, p.version)
    return out


def moved_major(raw: dict[str, Any], where: Path, top: str) -> None:
    """A shared domain's new major (ADR-0071 §4): when the domain at the bottom of a chain is no
    longer the major its lowest layer names, every layer above was checked against the old one.
    Refuse, naming each, before any of them is applied. `top` names the file `raw` came from."""
    layers: list[tuple[str, str, str]] = []            # (kind, name, file)
    file, seen = top, 0
    while isinstance(raw, dict) and ("policy" in raw or "binding" in raw) and seen <= MAX_LAYERS:
        kind = "policy" if "policy" in raw else "binding"
        layers.append((kind, str(raw.get(kind)), file))
        frm, names = raw.get("from"), str(raw.get("for") or "")
        if not isinstance(frm, str):
            return
        nxt = (where / frm).resolve()
        try:
            below = load_yaml(nxt.read_text())
        except (OSError, ValueError):
            return                                      # the layer's own load names this
        if isinstance(below, dict) and "domain" in below and "policy" not in below:
            name, _, major = names.partition("@")
            have = int(below.get("version") or 1)
            if name == below.get("domain") and major.isdigit() and int(major) < have:   # a higher one: the layer says so
                shown = ", ".join(f"{k} {n} ({f})" for k, n, f in layers)
                raise ValueError(fixed(
                    f"{name} is now {name}@{have}, but these layers were checked against {name}@{major}: {shown}",
                    f"check each against {name}@{have} (run the harness on the top one), then change `for` in "
                    f"{layers[-1][2]} to {name}@{have} (the layers above it keep theirs); a pinned composition "
                    "moves its `domain` too"))
            return
        raw, where, file, seen = below, nxt.parent, frm, seen + 1


def resolve(raw: dict[str, Any], where: Path) -> dict[str, Any]:
    """The raw declaration a file stands for: a domain as it is, or a policy applied, layer by
    layer, on the domain its `for` chain ends at. `where` is the file's directory."""
    chain: list[Policy] = []
    seen: set[Path] = set()
    while is_policy(raw):
        try:
            p = Policy.model_validate(raw)
        except ValidationError as e:
            raise ValueError(plain(e, f"policy {raw.get('policy')}", POLICY_DOC)) from None
        chain.append(p)
        nxt = (where / p.from_).resolve()
        if nxt in seen or len(chain) > MAX_LAYERS:
            raise ValueError(fixed(f"policy {p.policy}: its `from` chain loops or is longer than {MAX_LAYERS}",
                                   "point each policy's `from` at the layer below it, ending at a domain"))
        seen.add(nxt)
        try:
            raw = load_yaml(nxt.read_text())
        except OSError as e:
            raise ValueError(fixed(f"policy {p.policy}: cannot read `from: {p.from_}` ({e.strerror})",
                                   "point `from` at the file of the layer it builds on, relative to the policy")) from None
        where = nxt.parent
        if isinstance(raw, dict) and "binding" in raw:
            raise ValueError(fixed(f"policy {p.policy}: `from: {p.from_}` is a binding, which only names who and where",
                                   "point `from` at the domain or policy the binding is for; a binding is the top "
                                   "layer (ADR-0071 §1)"))
    for p in reversed(chain):
        raw = apply_policy(raw, p)
    out = {k: v for k, v in raw.items() if k != "_layer"}
    if chain:
        out["_policy_settings"] = [(p.policy, dict(p.settings)) for p in reversed(chain)]
    return out
