# ADR-0071: A company binds and assembles shared domains

- Link: ④ shared language, ⑤ evolves · Status: **accepted**, 2026-12-05 (the researcher: "다 추천대로 진행해주고 머지도 해도 돼"). Drafted by the
  assistant at the researcher's request, after ADR-0070 ("둘 다 동의해, 그 순서대로 진행해줘").
  The decisions marked **(decide)** are the researcher's.
- Builds on: ADR-0026 (composition through published interfaces), ADR-0063 (`builds_on`,
  gap signals), ADR-0069 (policies, settings, observed facts), ADR-0070 (terms: binding,
  assembly). Changes no link or hypothesis.

## Context

ADR-0070 splits what a company adds on a shared domain into three layers: **policy** (narrows,
ADR-0069), **binding** (fills names with the company's own) and **assembly** (combines units into
a workflow or product). Policy is built. Today the other two are scattered or missing:

- Roles become people through the host's identity provider; actions become systems through each
  effect's `call`; observed facts become reads through host code. Nothing says, in one checked
  place, *which* team holds a role or *which* system and read a company uses.
- How a logical unit (an action, an object) maps onto running parts (a job, a service, a stream
  app) is recorded nowhere. In the anonymous cases of ADR-0070 (case 4) this mapping was
  many-to-many, different per company, and itself a decision someone had to make.
- A composition (ADR-0026) names member files and an interface major, but not the version of a
  shared domain it was checked against. When the shared domain moves, nothing says which
  company's layers must be checked again.
- A unit the shared domain lacks is added through `builds_on` (ADR-0063), which already raises an
  `extends-domain` gap signal. That path stays.

## Decision

### 1. Binding is its own layer, separate from policy
A binding file names the layer it fills (`for: <name>@<major>`, `from: <file>`, as a policy does)
and only *names*; it adds no precondition, effect or state:

```yaml
binding: shop-ops
for: refunds@1                 # a domain, or a policy on it
from: shop.policy.yaml
roles:                         # across: who
  support: {team: cs-tier-2}
actions:                       # across: where
  refund_order: {system: payments-api}
observed:                      # across: from which source
  Order.days_since_purchase: {source: orders-db}
runs_on:                       # down: which running parts carry a logical unit
  refund_order: [payments-api/refund-job, ledger-stream/refund-sink]
```

- Every key must name something the layer below declares, and every value is the company's own
  name, opaque to Toprope. Loading refuses an unknown key and names the fix.
- **(decide)** A binding is separate from a policy. *Recommended*: separate. A policy is "what
  is allowed here" and is owned by whoever owns the rules; a binding is "who and where" and changes
  with reorganizations and migrations, which should not count as a rule change. Keeping them apart
  also keeps a binding unable to loosen anything. *Decided*: separate, as recommended.

### 2. Binding down is many-to-many, and each mapping is a decision
`runs_on` maps a logical unit to any number of running parts, and a running part may appear under
several units. Toprope checks only that the unit exists; the running parts' names come from the
organization's map (ADR-0070 §4). A change to `runs_on` is recorded as a decision (ADR-0072), with
the facts it was made from.

- **(decide)** Which units may be bound down. *Recommended*: actions and objects first; a whole
  domain later, if cases ask for it. The cases name logical units at the level of a job to be
  done, which in a declaration is an action or an object's lifecycle. *Decided*: actions and
  objects, as recommended.

### 3. Assembly pins the shared domains it was checked against
A company's composition says which major of each shared domain it was checked against:

```yaml
members:
  refunds: {declaration: shop.binding.yaml, interface: 1, domain: refunds@1}
```

- A member's `declaration` may be the domain, a policy or a binding on it; loading follows the
  chain (ADR-0069) and refuses when the chain does not end at the pinned `domain`.
- A unit the shared domain lacks is added in a company-local domain that `builds_on` it, as
  ADR-0063 says. That raises `extends-domain`, which is how the shared domain's owner learns which
  units companies keep adding. This ADR adds no new way to add a unit.

### 4. A shared domain's new major re-checks every company layer
When a shared domain's major changes, each company's policy, binding and composition still names
the old major and fails to load until its owner moves it, naming each layer to check. A minor
change (a new optional stage off by default, a new setting with a default, a new action) loads
under the old pin and is re-checked by the harness. **(decide)** What counts as minor.
*Recommended*: a change after which every scenario and invariant check of the layers above still
passes unchanged; anything else is a major. *Decided*: as recommended.

## Consequences
- Implementation, in order: the binding file and its loader (§1), `runs_on` (§2), the pinned
  `domain` in compositions (§3), the major check (§4). Each in its own sub-PR, with tests that
  fail before it.
- The paid-media PoC rerun uses one binding per operator, which also shows whether §1's
  separation holds on a real case.
- Bindings hold company names. They live in the company's repository, never in this one; this
  repository's examples use anonymous names only.

## Rejected
- **Bind inside the policy file.** Simpler to load, but every reorganization would become a rule
  change with its proposal and approval, and the owner of "who" is often not the owner of "what
  is allowed".
- **Model running parts as objects in the domain.** Running parts differ per company and change
  with migrations; putting them into the shared domain would make every company's infrastructure
  part of the shared language.
- **No pin; always take the latest shared domain.** A company would silently run rules it never
  checked.
