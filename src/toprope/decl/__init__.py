"""Declarations: models, loading, structural validation and the domain interface."""

from __future__ import annotations

from pathlib import Path

from .interface import Element, InterfaceDiff, ReviewDiff, diff_interface, interface, review_contents, review_diff, review_elements
from .models import Domain
from .validate import Issue, check_handoffs, validate_domain
from .yamlio import load_yaml


def load_domain(path: str | Path) -> Domain:
    """Load and parse a `*.domain.yaml`, or a policy file (ADR-0069): then the domain its `for`
    chain ends at, with each policy's additions. Raises pydantic.ValidationError on shape errors,
    and ValueError, naming the fix, where a policy does not fit the layer below it."""
    from .policy import resolve
    p = Path(path)
    return Domain.model_validate(resolve(load_yaml(p.read_text()), p.parent))


__all__ = ["Domain", "Element", "ReviewDiff", "check_handoffs", "review_contents", "review_diff", "review_elements", "Issue", "InterfaceDiff", "diff_interface", "interface",
           "load_domain", "load_yaml", "validate_domain"]
