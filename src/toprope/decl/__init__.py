"""Declarations: models, loading, structural validation and the domain interface."""

from __future__ import annotations

from pathlib import Path

from .interface import Element, InterfaceDiff, ReviewDiff, diff_interface, interface, review_contents, review_diff, review_elements
from .models import Domain
from .validate import Issue, check_handoffs, validate_domain
from .yamlio import load_yaml


def load_domain(path: str | Path) -> Domain:
    """Load and parse a `*.domain.yaml`, or a policy file (ADR-0069): then the domain its `for`
    chain ends at, with each policy's additions; or a binding (ADR-0071): then the layer it binds,
    with its names in `binding_of(d)`. Raises pydantic.ValidationError on shape errors,
    and ValueError, naming the fix once, where a policy or a setting does not fit the layer below it."""
    from pydantic import ValidationError

    from . import binding as bindings
    from .policy import moved_major, plain, resolve
    p = Path(path)
    raw, where, bound = load_yaml(p.read_text()), p.parent, None
    moved_major(raw, where, p.name)              # a shared domain's new major names every layer (ADR-0071 §4)
    if bindings.is_binding(raw):                 # a company's names on the layer below (ADR-0071 §1)
        bound = bindings.parse(raw)
        raw, where = bindings.below(bound, where)
    raw = resolve(raw, where)
    if bound is not None:
        bindings.check(bound, raw)
    try:
        d = Domain.model_validate(raw)
    except ValidationError as e:
        # a setting or a policy that does not fit (ADR-0069) is one message, with its fix; a shape
        # error stays a ValidationError for the callers that report each field
        if raw.get("_policy_settings") is not None or raw.get("settings"):
            if all((x.get("ctx") or {}).get("error") is not None and not x.get("loc") for x in e.errors()):
                raise ValueError(plain(e, doc="write it as docs/domain-schema.md shows")) from None
        raise
    d._binding = bound
    return d


def binding_of(d: Domain):
    """The company's binding a declaration was loaded through (ADR-0071 §1), or None."""
    return d._binding


__all__ = ["binding_of", "Domain", "Element", "ReviewDiff", "check_handoffs", "review_contents", "review_diff", "review_elements", "Issue", "InterfaceDiff", "diff_interface", "interface",
           "load_domain", "load_yaml", "validate_domain"]
