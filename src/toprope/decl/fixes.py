"""What to do about each issue the declaration check reports (ADR-0049, ADR-0053 §5).

An issue is returned, not raised, so the error scan does not read it. Each code's fix is here
instead, and `Issue` adds it to its message. A message that names a more exact fix of its own (built
with `fixed`) keeps that one. `tests/test_issue_fixes.py` fails on a code written in the package
without a fix here.
"""
from __future__ import annotations

ISSUE_FIXES: dict[str, str] = {
    "bad-fixture": "write each fixture as one object type key over its data, with an `id`",
    "bad-quantifier": "write it as all(LIST, x, PREDICATE) with a new bare name second",
    "bad-state-field": "point `field` at an enum property of the object; its values are the states",
    "bad-wire": "write the wire as `from: <member>.<handoff>` and `to: <member>.<action>`",
    "duplicate-id": "rename one of them so every id is unique",
    "duplicate-member": "list each domain once under `members`",
    "duplicate-wire": "keep one wire for that handoff and delete the other",
    "handoff-actor": "let the receiving action name the handoff's sender in its actor rule",
    "interface-major": "point the handoff at the receiving domain's current major version",
    "invalid-param-name": "rename the param to letters, digits and underscores, not starting with a digit",
    "member-name": "use the member domain's declared `domain:` name as its key",
    "missing-cell": "add the cell: a next state, a `deny` with its reason, or `n/a`",
    "missing-input": "add the input under `with`",
    "missing-param": "give the param in the handoff's `params`",
    "missing-row": "add a matrix row for the state, or remove the state from the enum",
    "mixed-external": "give the external caller an action of its own",
    "needs-params": "give each required param, or mark it `optional: true` in the action",
    "not-system": "add `system` to the action's `actor`, or name another action",
    "param-type": "pass a value of the param's declared type",
    "parse-error": "fix the expression's syntax; docs/domain-schema.md lists what a check may write",
    "referrers-in-invariant": "move the rule to a precondition, or declare the invariant `scope: cross`",
    "reply-actor": "add the kernel to the reply action's `actor`",
    "reply-param": "declare the param the kernel replies with on the reply action",
    "reply-param-type": "declare the reply action's param with the type the kernel replies with",
    "reply-target": "point the reply at an action on the object that made the call",
    "reserved-param": "rename the param; that name is one every action already carries",
    "rule-covers-nothing": "point the rule at a state or property an action reaches, or remove it",
    "sum-never-moves": "let the action that records the change set the property the sum adds, or add another",
    "timer-never-fires": "fire the timer in a state where its action is allowed, or allow it there",
    "unassigned-actor": "name the roles that may take the action in its `actor`",
    "unknown-action": "use an action declared under `actions`, or declare it",
    "unknown-domain": "use a published domain's name, or publish it first",
    "unknown-handoff": "use a handoff the sending member declares",
    "unknown-input": "remove the input, or use one the service takes",
    "unknown-link": "use a link declared under `links` whose end is this object",
    "unknown-member": "use a member listed under `members`",
    "unknown-object": "use an object declared under `objects`, or declare it",
    "unknown-param": "use a param the action declares, or declare it",
    "unknown-path": "use a property the object declares, or follow a declared link",
    "unknown-reply": "point `reply` at a declared action",
    "unknown-reservation": "name a reservation declared under `reservations`",
    "unknown-role": "use a role listed under `roles`, or add it there",
    "unknown-root": ("start the path with target, actor, params or new; to write a word itself, "
                     "quote it (in YAML, \"'word'\", since YAML drops plain quotes)"),
    "unknown-service": "use one of the kernel services the message lists",
    "unknown-state": "use a value of the object's state enum, or add it there",
    "unset-on-create": "set the property in the create action's effects, or make it optional",
    "unsupported-effect": "set the property in the create action's params instead",
    "observed-by": "name the action that records the value: one on the same object whose effects set it",
    "unwired-handoff": "wire the handoff under `wires`, or remove it",
    "upstream-service": "call the upstream tool through toprope-proxy, not as a kernel service",
    "wire-mismatch": "point the wire at the action the handoff declares",
    "wrong-object": "name an action whose target is this object",
}
