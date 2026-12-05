"""Declaration models (docs/domain-schema.md). Strict: unknown keys are errors, so typos surface."""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Literal, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    StringConstraints,
    field_serializer,
    model_validator,
)

from ..errors import fixed

Ident = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_-]*$")]
RESERVED_ACTORS = {"system", "external:kernel"}   # other `external:<source>` actors: M0b (ADR-0028)
UNASSIGNED = "unassigned"      # the role an importer names until a person says who acts (ADR-0051)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


def not_yet(construct: str, milestone: str, coord: str) -> ValueError:
    """A construct defined in schema v1 but not implemented by this kernel (ADR-0023). It writes a
    `not-built` signal with the schema path `coord` (ADR-0063 §1)."""
    from ..gaps import record
    record("not-built", f"schema:{coord}")
    return ValueError(f"`{construct}` is defined in schema v1 (docs/domain-schema.md) but not "
                      f"implemented until {milestone}; refusing to run it silently")


class Status(str, Enum):
    proposed = "proposed"
    confirmed = "confirmed"
    unknown = "unknown"


class Source(Strict):
    kind: Literal["system", "record", "interview", "use", "policy"]   # policy: added by a policy (ADR-0069)
    ref: str | None = None
    quote: str | None = None


class Provenance(Strict):
    """Every element may carry where it came from and whether a human confirmed it (ADR-0004)."""

    source: Source | None = None
    status: Status | None = None


class Fresh(Strict):
    """How long an observed value may be trusted: one of `days`, `hours` or `minutes`."""
    days: float | None = None
    hours: float | None = None
    minutes: float | None = None

    @model_validator(mode="after")
    def _one(self) -> Fresh:
        if sum(x is not None for x in (self.days, self.hours, self.minutes)) != 1:
            raise ValueError(fixed("`fresh_for` takes one of `days`, `hours` or `minutes`", "write e.g. `{hours: 1}`"))
        return self

    def seconds(self) -> float:
        return (self.days or 0) * 86400 + (self.hours or 0) * 3600 + (self.minutes or 0) * 60


class Observed(Strict):
    """A value read from outside (ADR-0069 §3): the action that records it, and how long it holds.
    A precondition or rule that reads it when it is older, or never recorded, refuses (`stale`)."""
    by: str
    fresh_for: Fresh


class Property(Strict):
    type: Literal["string", "integer", "number", "boolean", "datetime"] | None = None
    enum: list[str] | None = None
    optional: bool = False
    min: float | None = None
    max: float | None = None
    read: list[str] | None = None          # roles that may read it (ADR-0042 §3): defined, M0b
    observed: Observed | None = None       # read from outside; trusted only while fresh (ADR-0069 §3)

    @model_validator(mode="after")
    def _one_kind(self) -> Property:
        if (self.type is None) == (self.enum is None):
            raise ValueError(fixed("a property has exactly one of `type` or `enum`",
                                   "give the property `type` or `enum`, not both"))
        if self.read is not None:
            raise not_yet("read visibility (`read`)", "M0b", "objects.properties.read")
        return self


class ObjectType(Provenance):
    description: str | None = None
    properties: dict[str, Property] = Field(default_factory=dict)
    read: list[str] | None = None          # roles that may read objects of this type (ADR-0042 §3)

    @model_validator(mode="after")
    def _read_not_yet(self) -> ObjectType:
        if self.read is not None:
            raise not_yet("read visibility (`read`)", "M0b", "objects.read")
        return self


class Link(Provenance):
    from_: str = Field(alias="from")
    to: str
    cardinality: Literal["one-to-one", "one-to-many", "many-to-one", "many-to-many"]
    required: bool = False


class Param(Strict):
    type: Literal["string", "integer", "number", "boolean", "datetime"] | None = None
    enum: list[str] | None = None
    ref: str | None = None
    many: bool = False
    optional: bool = False

    @model_validator(mode="after")
    def _one_kind(self) -> Param:
        if sum(x is not None for x in (self.type, self.enum, self.ref)) != 1:
            raise ValueError(fixed("a param has exactly one of `type`, `enum` or `ref`",
                                   "give the param one of `type`, `enum` or `ref`"))
        return self


class Precondition(Provenance):
    id: Ident
    check: str
    reason: str


class ActorRule(Strict):
    role: str
    where: str | None = None


class Effect(Strict):
    set: dict[str, Union[str, int, float, bool, None]] | None = None
    create: str | None = None   # not in v1: rejected at compile time (ADR-0021)
    call: str | None = None     # a kernel service (ADR-0028)
    with_: dict[str, str] = Field(default_factory=dict, alias="with")   # service input → expression
    reply: str | None = None    # the action that receives the service's result

    @model_validator(mode="after")
    def _one_kind(self) -> Effect:
        if sum(x is not None for x in (self.set, self.create, self.call)) != 1:
            raise ValueError(fixed("an effect is exactly one of `set`, `create` or `call`",
                                   "split the effect so each has one of `set`, `create` or `call`"))
        if self.call is None and (self.with_ or self.reply):
            raise ValueError(fixed("`with` and `reply` belong to a `call` effect",
                                   "add `call:`, or remove `with` and `reply`"))
        if self.call is not None and not self.reply:
            raise ValueError(fixed("a `call` effect names the `reply` action that receives the result",
                                   "add `reply:` with the action that receives the result"))
        return self


class Within(Strict):
    """How long an approval counts: one of `days`, `hours` or `minutes` (ADR-0066 §2)."""
    days: float | None = None
    hours: float | None = None
    minutes: float | None = None

    @model_validator(mode="after")
    def _one(self) -> Within:
        given = [x for x in (self.days, self.hours, self.minutes) if x is not None]
        if len(given) != 1 or given[0] <= 0:
            raise ValueError(fixed("`within` is one of {days: N}, {hours: N} or {minutes: N}, more than 0",
                                   "give exactly one of them"))
        return self

    def seconds(self) -> float:
        return (self.days or 0) * 86400 + (self.hours or 0) * 3600 + (self.minutes or 0) * 60


class Approvals(Strict):
    """Who must approve before an action applies (ADR-0015, ADR-0066 §2): `count` people holding
    `from_role`, one person from each role of `from_each`, or both. A call that does not complete
    them is recorded and answered `pending`; the one that completes them applies the action."""
    count: Annotated[int, Field(ge=1)] | None = None
    from_role: str | None = None
    from_each: list[str] | None = None
    distinct: bool = True
    within: Within | None = None

    @model_validator(mode="after")
    def _shape(self) -> Approvals:
        if (self.count is None) != (self.from_role is None):
            raise ValueError(fixed("`approvals` gives `count` and `from_role` together",
                                   "give both, e.g. {count: 2, from_role: reviewer}, or use `from_each`"))
        if self.count is None and not self.from_each:
            raise ValueError(fixed("`approvals` names who approves",
                                   "give {count: N, from_role: R}, or {from_each: [R1, R2]}"))
        if self.from_each is not None and len(set(self.from_each)) != len(self.from_each):
            raise ValueError(fixed("`from_each` names each role once", "remove the repeated role"))
        if not self.distinct:
            raise ValueError(fixed("`distinct: false` is not supported: one person approves an action once "
                                   "(ADR-0066 §2)", "remove `distinct`, or set it to true"))
        return self

    def roles(self) -> list[str]:
        return ([self.from_role] if self.from_role else []) + [r for r in self.from_each or [] if r != self.from_role]


class Action(Provenance):
    description: str
    actor: Annotated[list[Union[str, ActorRule]], Field(min_length=1)]
    target: str | None = None
    creates: str | None = None
    params: dict[str, Param] = Field(default_factory=dict)
    preconditions: list[Precondition] = Field(default_factory=list)
    effects: list[Effect] = Field(default_factory=list)
    records_decision: bool = False
    event: str | None = None
    applies_in: list[str] | None = None
    requires: Literal["human"] | None = None
    approvals: Approvals | None = None

    _added: set[str] = PrivateAttr(default_factory=set)        # params the kernel added, not declared
    _declared_rationale: bool = PrivateAttr(default=False)

    @model_validator(mode="after")
    def _rationale(self) -> Action:
        """A decision action takes an optional `rationale` (ADR-0041, Resolved 2): the reason a
        person gives, stored with the decision. Added here, after the declaration parses, so every
        surface offers it; a declared one is reported by validation (`reserved-param`)."""
        if self.records_decision:
            if "rationale" in self.params:
                self._declared_rationale = True
            else:
                self.params["rationale"] = Param(type="string", optional=True)
                self._added.add("rationale")
        return self

    @field_serializer("params")
    def _declared_params(self, params: dict[str, Param]) -> dict[str, Any]:
        """Dump what was declared, so a dumped action validates again to the same action."""
        return {k: v for k, v in params.items() if k not in self._added}

    @model_validator(mode="after")
    def _target_or_creates(self) -> Action:
        if (self.target is None) == (self.creates is None):
            raise ValueError(fixed("an action has exactly one of `target` or `creates`",
                                   "give the action `target` (it acts on an object) or `creates` (it makes one)"))
        if self.approvals is not None and self.creates is not None:
            raise ValueError(fixed("approvals are recorded on the object they are for, so a create action "
                                   "cannot have them (ADR-0066 §2)",
                                   "create the object first, then give `approvals` to an action with a `target`"))
        for r in self.actor:
            if isinstance(r, str) and r.startswith("external:") and r != "external:kernel":
                raise not_yet("external actors other than `external:kernel` (ADR-0028)", "M0b", "actions.actor.external")
        return self

    @property
    def object_type(self) -> str:
        return self.target or self.creates  # type: ignore[return-value]


class Deny(Provenance):
    deny: str


class Target(Provenance):
    to: str


class ByRole(Provenance):
    """Per-role outcome: {by_role: {approver: approved, eng: {deny: "..."}}}. Roles not listed
    are `n/a` for this cell (docs/semantics.md step 5 resolves the actor's role)."""

    by_role: dict[str, Union[str, Deny]]


# A matrix cell: "<state>" | "n/a" | "undecided" | {deny: reason} | {to: state, ...} | {by_role: {...}}
Cell = Union[str, Deny, Target, ByRole]


class Transitions(Strict):
    field: str
    initial: str | None = None
    matrix: dict[str, dict[str, Cell]]


class Invariant(Provenance):
    id: Ident
    on: str
    check: str
    reason: str
    scope: Literal["aggregate", "cross"] = "aggregate"
    enforced_by: str | None = None
    # A cross invariant may be broken for this many consecutive explored states (ADR-0060 §1):
    # how late an observer may see a change.
    within: Annotated[int, Field(ge=0)] | None = None

    @model_validator(mode="after")
    def _cross_not_yet(self) -> Invariant:
        if self.enforced_by is not None and self.scope != "cross":
            raise ValueError(fixed("`enforced_by` is only valid on `scope: cross` invariants",
                                   "remove `enforced_by`, or make the invariant `scope: cross`"))
        if self.within is not None and self.scope != "cross":
            raise ValueError(fixed("`within` is only valid on `scope: cross` invariants: the gate guards an "
                                   "aggregate one, so it is never broken", "remove `within`, or make it `scope: cross`"))
        # Without `enforced_by`: checked by the harness and TLC, not guarded (ADR-0060 §1). With it:
        # the reservation enforces it at the gate (ADR-0062 §2); the check documents intent.
        return self


class OperationStep(Strict):
    """One write of an operation: an action, its target and its params, each an expression over
    the operation's `params` (ADR-0060 §2). With `for_each`, the step fans out (ADR-0066 §3): the
    expression is read from the object `from` names, when the step is reached, and the step is taken
    once for each item, with `item` bound in `target` and `params`."""
    do: str
    target: str
    params: dict[str, str] = Field(default_factory=dict)
    for_each: str | None = None
    from_: str | None = Field(default=None, alias="from")

    @model_validator(mode="after")
    def _fan_out(self) -> OperationStep:
        if (self.for_each is None) != (self.from_ is None):
            raise ValueError(fixed("a step's `for_each` and `from` go together",
                                   "give both: `for_each` the list, `from` the object it is read from"))
        return self


class Operation(Provenance):
    """One request that writes several objects in order (ADR-0060 §2). Each step is an ordinary
    command, taken by `system` (the worker) with the key `op:<run>:<k>`; nothing is rolled back."""
    description: str
    actor: Annotated[list[str], Field(min_length=1)]     # the roles that may start it
    params: dict[str, Param] = Field(default_factory=dict)
    steps: Annotated[list[OperationStep], Field(min_length=1)]
    retries: Annotated[int, Field(ge=0)] = 0
    resume: bool = False


class World(Strict):
    fixtures: list[dict[str, dict[str, Any]]] = Field(default_factory=list)
    actors: dict[str, list[str]] = Field(default_factory=dict)


class Step(Strict):
    actor: dict[str, Any] = Field(default_factory=dict)
    advance: dict[str, Any] | None = None
    do: str | None = None
    read: dict[str, Any] | None = None
    target: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    expect: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _do_or_read(self) -> Step:
        if self.advance is not None:
            raise not_yet("scenario `advance` steps", "M0b", "scenarios.steps.advance")
        if (self.do is None) == (self.read is None):
            raise ValueError(fixed("a step has exactly one of `do` or `read`",
                                   "give the step `do` or `read`, not both"))
        if not self.actor:
            raise ValueError(fixed("a `do` or `read` step needs an actor",
                                   "add `actor:` with the role that takes the step"))
        return self


class Scenario(Provenance):
    """An example run the harness replays. An element (it carries provenance): an agent's
    scenario is proposed until a person confirms it."""
    id: Ident
    given: dict[str, Any] = Field(default_factory=dict)
    steps: list[Step]


class SuccessMetric(Strict):
    name: str
    direction: Literal["up", "down"]
    definition: str | None = None


class Purpose(Strict):
    """Why the domain exists (metadata only; never changes behavior)."""

    problem: str
    success_metric: SuccessMetric | None = None
    announcement: str | None = None


class RuleRoles(Strict):
    roles: Annotated[list[str], Field(min_length=1)]


class RuleCheck(Strict):
    """A check-language expression over `actor`, `target` and `params` (ADR-0048 §1)."""
    check: str


class Rule(Provenance):
    """An outcome rule (ADR-0048): whatever action brings it about, `on` (an object's state, or a
    property an effect sets) may be reached only by an actor that meets `requires`."""

    on: str
    requires: Union[Literal["human"], RuleRoles, RuleCheck]
    reason: str


NOT_YET = {"functions": "M0b", "external": "M0b"}


class Reservation(Provenance):
    """A guard over other objects, isolated by a stream of its own per key (ADR-0015, ADR-0062 §2).
    An `on` object in a `while_in` state holds a claim on the key `key` names; at most `capacity`
    claims (`None`: any number). A `blocks` action on the object whose id is the key is refused
    while a claim is held, and otherwise closes the key to new claims."""
    on: str
    key: str
    while_in: Annotated[list[str], Field(min_length=1)]
    capacity: Annotated[int, Field(ge=1)] | None = 1
    blocks: list[str] = Field(default_factory=list)


class TimerAfter(Strict):
    """How long an object stays in a state before its timer fires: one of `days`, `hours` or
    `minutes`, or a property of the object (`field`) read in `unit` (ADR-0015, ADR-0059)."""
    days: float | None = None
    hours: float | None = None
    minutes: float | None = None
    field: str | None = None
    unit: Literal["days", "hours", "minutes"] | None = None

    @model_validator(mode="after")
    def _one_form(self) -> TimerAfter:
        fixed_ = [x for x in (self.days, self.hours, self.minutes) if x is not None]
        if (len(fixed_) == 1) == bool(self.field or self.unit) or (self.field is None) != (self.unit is None):
            raise ValueError(fixed("a timer's `after` is one of {days: N}, {hours: N}, {minutes: N} or "
                                   "{field: F, unit: U}", "give exactly one of them"))
        if fixed_ and fixed_[0] < 0:
            raise ValueError(fixed("a timer's `after` is not negative", "give 0 or more"))
        return self

    def seconds(self, state: dict[str, Any]) -> float | None:
        """The delay for an object in this state; None when its `field` is not a number."""
        per = {"days": 86400, "hours": 3600, "minutes": 60}
        if self.field is None:
            return (self.days or 0) * 86400 + (self.hours or 0) * 3600 + (self.minutes or 0) * 60
        v = state.get(self.field)
        return v * per[self.unit or "days"] if isinstance(v, (int, float)) and not isinstance(v, bool) else None


class Timer(Provenance):
    """An action the `system` actor takes once an object has been in a state for a while (ADR-0015,
    ADR-0059). It fires once per entry into `in_state`, when the execution ticks."""
    on: str
    in_state: str
    after: TimerAfter
    do: str


class Reaction(Provenance):
    """An action the `system` actor takes on the objects related to one that changed, when `when`
    becomes true for it (ADR-0059)."""
    on: str
    when: str
    to: str
    do: str


class HandoffWhen(Strict):
    action: str
    outcome: Literal["ok"] = "ok"


class HandoffTo(Strict):
    domain: Ident
    interface: Annotated[str, StringConstraints(pattern=r"^[0-9]+\.x$")]   # a major range, e.g. "1.x"
    action: str


class Handoff(Provenance):
    """A typed request into another domain's published interface, sent from the outbox after
    the sender's action is appended (ADR-0022, docs/semantics.md step 12)."""

    when: HandoffWhen
    to: HandoffTo
    params: dict[str, str] = Field(default_factory=dict)   # receiver param → expression
    target: str                                              # expression: the receiver's target id


class Approval(Strict):
    """How a commit of this domain is approved (ADR-0046)."""
    # The commit's author may not approve it (charter §5, no self-approval). Off by default: in
    # M1 each self domain has one owner, who both commits and approves (ADR-0032).
    distinct_from_author: bool = False


class BuildsOn(Strict):
    """The domain declaration an internal one builds on (ADR-0063 §2): `ads@3`, or a mapping with
    the file (`from`, relative to the declaration) so the two can be compared."""
    domain: Ident
    version: Annotated[int, Field(ge=1)]
    from_: str | None = Field(None, alias="from")

    @model_validator(mode="before")
    @classmethod
    def _shorthand(cls, v: Any) -> Any:
        if isinstance(v, str):
            name, sep, ver = v.partition("@")
            if not sep or not ver.isdigit():
                raise ValueError(fixed(f"`builds_on: {v}` is not <domain>@<version>",
                                       "write it as `ads@3`, or `{domain: ads, version: 3, from: <file>}`"))
            return {"domain": name, "version": int(ver)}
        return v


class Setting(Strict):
    """A knob the domain opens, as it runs: its value, the range still open, and who set it
    (ADR-0069 §2). Written by loading; a declaration declares its knobs under `settings:` with a
    range and a default (decl/settings.py)."""

    type: Literal["integer", "number", "boolean"]
    value: Any
    min: Any = None
    max: Any = None
    says: str | None = None
    set_by: str = "domain"


class Domain(Strict):
    domain: Ident
    version: Annotated[int, Field(ge=1)]
    builds_on: BuildsOn | None = None
    owner: str | None = None
    purpose: Purpose | None = None
    handoffs: dict[str, Handoff] = Field(default_factory=dict)
    reservations: dict[str, Reservation] = Field(default_factory=dict)
    timers: dict[str, Timer] = Field(default_factory=dict)
    reactions: dict[str, Reaction] = Field(default_factory=dict)
    operations: dict[str, Operation] = Field(default_factory=dict)
    functions: dict[str, Any] | None = None
    external: dict[str, Any] | None = None
    glossary: dict[str, str] = Field(default_factory=dict)
    roles: list[str] = Field(default_factory=list)
    objects: dict[str, ObjectType] = Field(default_factory=dict)
    links: dict[str, Link] = Field(default_factory=dict)
    actions: dict[str, Action] = Field(default_factory=dict)
    transitions: dict[str, Transitions] = Field(default_factory=dict)
    rules: dict[str, Rule] = Field(default_factory=dict)
    invariants: list[Invariant] = Field(default_factory=list)
    world: World = Field(default_factory=World)
    scenarios: list[Scenario] = Field(default_factory=list)
    approval: Approval = Field(default_factory=Approval)
    settings: dict[str, Setting] = Field(default_factory=dict)   # resolved at load (ADR-0069 §2)

    _unresolved: Any = PrivateAttr(default=None)    # (raw, policy settings) before settings were applied
    _declared: dict[str, str] = PrivateAttr(default_factory=dict)   # an expression as resolved -> as written
    _binding: Any = PrivateAttr(default=None)       # the company's names it was loaded through (ADR-0071 §1)

    @model_validator(mode="wrap")
    @classmethod
    def _settings(cls, v: Any, handler: Any) -> Domain:
        """Apply settings (ADR-0069 §2) on every path a declaration is validated by: from a file,
        a commit, a draft. A policy's values come under `_policy_settings` (decl/policy.py)."""
        if not isinstance(v, dict) or not _unapplied(v):
            return handler(v)
        from .settings import DECLARED, apply_settings
        raw = {k: x for k, x in v.items() if k != "_policy_settings"}
        layers = list(v.get("_policy_settings") or [])
        applied = apply_settings(raw, layers)
        declared = applied.pop(DECLARED)
        d = handler(applied)
        d._unresolved = (raw, layers)
        d._declared = declared
        return d

    @model_validator(mode="after")
    def _not_yet(self) -> Domain:
        for key, milestone in NOT_YET.items():
            if getattr(self, key):
                raise not_yet(key, milestone, key)
        return self


def _unapplied(v: dict[str, Any]) -> bool:
    if "_policy_settings" in v:
        return True
    st = v.get("settings")
    if isinstance(st, dict) and any(isinstance(x, dict) and "value" not in x for x in st.values()):
        return True
    for tr in (v.get("transitions") or {}).values():
        for row in ((tr or {}).get("matrix") or {}).values():
            if any(isinstance(c, dict) and ({"when", "unless"} & set(c)) for c in (row or {}).values()):
                return True
    return False


def with_settings(d: Domain, assign: dict[str, Any]) -> Domain:
    """`d` with some settings at other values in their open range (the harness's corners)."""
    from .settings import DECLARED, apply_settings
    raw, layers = d._unresolved
    applied = apply_settings(raw, layers, assign)
    declared = applied.pop(DECLARED)
    out = Domain.model_validate(applied)
    out._unresolved = d._unresolved
    out._declared = declared
    out._binding = d._binding
    return out
