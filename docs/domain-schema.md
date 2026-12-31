# Domain schema v1

Link: ① ② ③ ④. **The complete declaration language** (ADR-0023). Every construct is defined
here, with its status. A construct marked *defined* has fixed syntax and meaning, but the
kernel rejects it with a clear "not implemented yet" error until its milestone. Machine-
readable schemas: [`schema/domain.v1.schema.json`](../schema/domain.v1.schema.json) and
[`schema/representation.v1.schema.json`](../schema/representation.v1.schema.json).

| Construct | Section | Status |
|---|---|---|
| `domain`, `version`, `owner`, `glossary`, `roles` | core | implemented (M0a) |
| `objects` (properties, provenance) | core | implemented (M0a) |
| `links` | core | implemented (M0a) |
| `actions`: actor rules (role, relation), `target`/`creates`, params, preconditions, `set` effects, `records_decision`, `event`, `applies_in`, `requires: human` | core | implemented (M0a) |
| `call` effects to kernel services, replies from `external:kernel` | [Kernel services](#kernel-services-adr-0028) | implemented (M0a, ADR-0028) |
| `transitions` (matrix cells: state, `deny`, `n/a`, `undecided`, `to`, `by_role`) | core | implemented (M0a) |
| `invariants` with `scope: aggregate` | core | implemented (M0a) |
| `world` (fixtures, actors), `scenarios` (`do`, `read` steps) | core, scenarios | implemented (M0a) |
| `purpose` (problem, success metric, announcement) | [Purpose](#purpose) | M0a (metadata only) |
| `builds_on` (the domain declaration this one builds on) | [Building on a domain](#building-on-a-domain-adr-0063) | implemented (ADR-0063): compared by `toprope-gaps` |
| `handoffs` | [Handoffs](#handoffs) | implemented (M0a, ADR-0024) |
| composition files (`*.composition.yaml`: members and wiring) | [Handoffs](#handoffs) | implemented (M0a, ADR-0026) |
| `approvals` on actions | [Approvals](#approvals) | implemented (ADR-0066), with `from_each` |
| `approval: {distinct_from_author}` | the commit's author may not approve it (ADR-0046) | implemented; off by default |
| `read` on objects and properties | [Read visibility](#read-visibility-adr-0042) | defined; M0b |
| `invariants` with `scope: cross`, no `enforced_by`; `within` | [Cross invariants, checked](#cross-invariants-checked-adr-0060) | implemented (ADR-0060): checked by the harness, not guarded |
| `invariants` with `scope: cross` + `reservations` | [Reservations](#cross-aggregate-invariants-and-reservations) | implemented (ADR-0062), with `blocks` |
| `operations` | [Operations](#operations-adr-0060) | implemented (ADR-0060); steps that fan out with `for_each` and `from` (ADR-0066) |
| `timers` | [Timers](#timers) | implemented (ADR-0059); scenario `advance` steps defined, not built |
| `reactions` | [Reactions](#reactions-adr-0059) | implemented (ADR-0059) |
| `functions` | [Functions](#functions) | defined; M0b |
| `external` sources and `external:<source>` actors | [External events](#external-events) | `external:kernel` and kernel-service effects in M0a (ADR-0028); other sources M0b |
| representation files and host overlays | [Representation](#representation-layer-adr-0008) | defined; M0b |
| `create` effects | — | **not in v1** (rejected, ADR-0021) |

The core is **Object, Link, Action**, plus a **transition matrix** and **invariants** per
stateful object (ADR-0010). What these are, and what each one drives, is explained in
[`domain-model.md`](domain-model.md): read it before this reference. How the domain is shown lives in a separate, separately compiled
**representation** layer (ADR-0008). Concepts not listed here (policy, execution contract,
flow orchestration) are added only by an ADR naming the need.

Do not confuse the deferred *execution contract* concept with the **domain interface**. The
domain interface is a compiler output that the representation layer and handoffs read
(ADR-0008).

```yaml
domain: example
version: 1
owner: SteamShon
glossary:                   # shared terms reused in MCP descriptions, UI labels, denial reasons
  readout: "The first analysis of an experiment's metrics after its planned duration."
roles: [pm, analyst, approver, eng]

objects:
  Hypothesis:
    properties:
      statement: {type: string}
  Metric:
    properties:
      name: {type: string}
  Experiment:
    description: A controlled test of one hypothesis.
    properties:
      name: {type: string}
      status: {enum: [draft, approved, running, ended, decided]}
      planned_days: {type: integer}
      started_at: {type: datetime, optional: true}
      approved_by: {type: string, optional: true}
    source: {kind: system, ref: "src/models/Experiment.ts"}
    status: confirmed
  Readout:
    description: Metric results of an experiment after its planned duration.
    properties:
      primary_delta: {type: number}
      guardrail_regressed: {type: boolean}

links:                      # a link is navigable from its `from` object by its name
  hypothesis:     {from: Experiment, to: Hypothesis, cardinality: many-to-one, required: true,
                   source: {kind: record, ref: "docs/experiments.md", quote: "Every experiment tests one hypothesis."},
                   status: confirmed}
  primary_metric: {from: Experiment, to: Metric, cardinality: many-to-one, required: true}
  guardrails:     {from: Experiment, to: Metric, cardinality: many-to-many}
  readout:        {from: Experiment, to: Readout, cardinality: one-to-one}

actions:
  approve_experiment:
    description: Approve a drafted experiment for launch.
    actor: [approver]
    target: Experiment
    params:
      note: {type: string, optional: true}
    preconditions:          # only conditions that do NOT depend on state; state lives in the matrix
      - id: has-guardrails
        check: count(target.guardrails) >= 1
        reason: An experiment needs at least one guardrail metric before approval.
    effects:
      - set: {target.approved_by: actor.id}
    records_decision: true  # produces a Decision: who, when, the params, the prior state, a rationale
  launch_experiment:
    description: Start traffic to an approved experiment.
    actor: [eng]
    target: Experiment
    effects:
      - set: {target.started_at: "now()"}

transitions:                # state × action → target state | deny(reason) | n/a | undecided
  Experiment:
    field: status
    initial: draft
    matrix:
      draft:
        approve_experiment: approved
        launch_experiment: {deny: "Launch requires approval."}
      approved:
        approve_experiment: {deny: "This experiment is already approved."}
        launch_experiment: running
      running:
        approve_experiment: {deny: "Only drafted experiments can be approved.",
                             source: {kind: interview, ref: "interview/2026-11-20#q7"}, status: confirmed}
        launch_experiment: n/a
      ended:                # reached by actions omitted from this example
        approve_experiment: n/a
        launch_experiment: undecided      # "can an ended experiment be relaunched?" → asked in the interview
      decided:
        approve_experiment: n/a
        launch_experiment: n/a

invariants:                 # must hold in every reachable state, after every step
  - id: running-has-approver
    on: Experiment
    check: target.status not in ['running', 'ended', 'decided'] or exists(target.approved_by)
    reason: Nothing runs without someone having approved it.
    source: {kind: interview, ref: "interview/2026-11-20#q9"}
    status: confirmed
  - id: running-has-start
    on: Experiment
    check: target.status not in ['running', 'ended', 'decided'] or exists(target.started_at)
    reason: A launched experiment records when it started.

world:                      # the expert's examples; the compiler grows a small world from them
  fixtures:
    - Hypothesis: {id: H1, statement: "A shorter signup raises activation."}
    - Metric: {id: M-activation, name: activation_rate}
    - Metric: {id: M-latency, name: p95_latency}
    - Experiment: {id: E-onboarding, name: "New onboarding", status: draft, planned_days: 14,
                   hypothesis: H1, primary_metric: M-activation, guardrails: [M-latency]}
    - Experiment: {id: E-bare, name: "No guardrails yet", status: draft, planned_days: 7,
                   hypothesis: H1, primary_metric: M-activation, guardrails: []}   # boundary for has-guardrails
  actors: {approver: [ana], eng: [eli], pm: [pat], analyst: [ann]}
```

## Rules

- Every element may carry `source` (`system` | `record` | `interview` | `use`, with a ref or
  quote) and `status` (`proposed` | `confirmed` | `unknown`). Agents write only `proposed`.
  Only humans confirm. Unknowns stay explicit instead of being guessed. The elements are
  objects, links, actions, preconditions, matrix cells, invariants, handoffs and scenarios;
  world fixtures and the glossary carry no provenance, so proposing them is logged instead.
- `description`, `reason` and `glossary` are written once and reused by every surface.
- **Effect values** in `set` are check-language expressions: `actor.id`, `"now()"`,
  `params.note`. A string literal is quoted inside the expression: `"'manual'"`.
- **Param names** are identifiers (letters, digits, `_`), so expressions can read them as
  `params.<name>`. `target_id`, `new_id`, `idempotency_key`, `thread_id` and `run_id` are
  reserved: every action surface carries them.
- `check` uses a small expression language: paths, comparison, `in` / `not in`, `and` / `or` /
  `not`, list literals, `+` / `-` / `*` on numbers (`*` binds tighter; ADR-0058), `count`, `exists`, `now`,
  `days_since`, `hours_since`, `minutes_since`, quantifiers over a list (`all(XS, x, P)`,
  `any(XS, x, P)`, `count(XS, x, P)`), `sum(XS, x, E)` (ADR-0077), `referrers('LINK')` and `referrers('LINK', OBJECT)`, `subset(A, B)` and `same(A, B)` (ADR-0059:
  see *Quantifiers and reverse references* below). `+` also joins a
  string with a string or an integer (ADR-0024); floats, booleans, null and lists
  are refused. The set operators and boolean combinators were added by ADR-0010. Any further
  extension requires an ADR.
- `records_decision: true` turns an action into an accumulated work decision (⑤). Every such
  action takes an optional `rationale` (string), the reason the person gives. The declaration
  model adds it, so every surface offers it; it is stored in the `DecisionRecorded` event when
  given. A decision action may not declare it (`reserved-param`); a non-decision action may, but
  then cannot become a decision action without renaming it (ADR-0041).
- **Transition matrix** (ADR-0010):
  - It is the single source for state-based rules. Every (state, action) cell is one of:
    a target state, `{deny: reason}`, `n/a`, `undecided`, or a per-role cell
    `{by_role: {approver: approved, eng: {deny: "..."}}}` (roles not listed are `n/a`).
  - A cell missing from a declared row is `undecided`, and the validator warns about it.
  - `n/a` denies with the standard reason "not applicable when <state>". It is recorded and
    never shown as available, and it is not asked about in the interview.
  - `undecided` cells deny with the reason "undecided" and are listed in every change report.
    No cell is ever silently allowed.
  - An action is allowed only if its matrix cell allows it, the actor has the role, and every
    non-state precondition holds. At runtime, an **invariant guard** also checks the
    resulting state before the event is appended (ADR-0012). If the guard triggers, the
    declaration is inconsistent: its matrix allows a transition that its invariants forbid.
    It is not a normal denial.
- **What a precondition's refusal tells the caller.** It keeps the declared `reason`, then says
  what must hold and what the target holds now, so the caller can fix its request without guessing:
  `the action is allowed when \`target.days_since_change >= settings.settle_days\` holds (here
  settings.settle_days is 7); now target.days_since_change is 2; change the object or the params
  first`. When another action, taken by other actors, moves the object from its state to where this
  one would, the refusal names it: `..., or have someone with the role lead take \`approve\`, which also
  moves the Change to approved`. A step a rule may not take is then shown its way on through a
  person.
  A check about who acts (it reads `actor.*`) ends instead with `ask someone for whom it holds to
  take it` (`change the params first, or ...` when it also reads params): another person, not other
  params, meets `target.proposed_by != actor.principal.id`. A `check` outcome rule ends the same way.
  - **Everything the check reads is shown to whoever is refused**: the check itself, the value of
    each setting it reads, and the value of each `target` path it reads, followed through links
    (`target.account.max_daily_budget`). Toprope cannot hide a value from a caller yet: `read`
    (ADR-0042 §3) is refused at load until M0b, and the refusal text already hides the check and
    its values for a domain that declares it. Until then, a value that some caller must not see
    does not belong in a check that caller can reach. Keep it out of the domain, or give the
    action only to callers who may see it. Hiding a value in your own tool's listing does not
    hide it in the refusal.
- **Invariants** are checked after every step of every generated test, at every level. The
  model interpreter runs **without** the guard, so it reports the violation itself. Runtime
  levels run **with** it, so they report an `InvariantGuardTriggered` event at the same step.
  Parity treats the two as the same outcome, and either one fails the harness.
- **World**: fixtures are the expert's realistic examples, not test data written for the
  harness. The compiler grows them into a small world: at least one instance per reachable
  state, every role as an actor, and boundary values for each non-state precondition. It
  reports unreachable states.

## Outcome rules (ADR-0048)

A rule about an outcome holds every action that reaches it, an action added later too:

```yaml
rules:
  only-a-person-confirms:
    on: Element.confirmed            # <Object>.<state>, or <Object>.<property> an effect sets
    requires: human                  # or {roles: [owner]}, or {check: 'actor.id != target.proposer'}
    reason: Only a person confirms an element.
```

- An action reaches `Object.state` when its matrix cell moves the object there (not when it stays),
  and `Object.property` when an effect sets it; a kernel-service call reaches what its reply
  reaches, and the rule is checked on the action that made the call. A `system` actor (the
  kernel's reply, a handoff) is not held to rules: it carries out what an allowed action asked.
- The interpreter checks rules after the matrix cell and before the preconditions; a refusal's
  code is the rule's id and its reason the rule's. The harness expects the same, cell by cell.
- An agent meets a roles rule only when its principal also holds one of the roles.
- A `check` rule is a check-language expression over `actor`, `target` and `params` (with the
  params of every action it covers); it fails closed. The TLA+ export adds it as a guard on the
  moves it covers. The capability diff does not read it: it never narrows who may act there.
- `python -m toprope.decl.rules suggest <domain.yaml>` promotes, mechanically, every outcome that
  every non-system action reaching it today reaches only with `requires: human` to a
  `requires: human` rule (`proposed`, its source naming those actions). It judges nothing: the rule
  says what the actions already say, so that an action added later is held to it too.
- The harness tries every cell a rule covers with an agent acting for the role's person, under a
  grant for the action (`rule-agent:` cases): `requires: human` on the action refuses it (`actor`),
  else the first rule it does not meet, else it is allowed as the person is. The generated guide
  lists each rule and the actions it covers, and the interview asks for rules at the invariants
  stage.
- The validator refuses a rule whose `on` names no state or property (`unknown-path`), and warns
  about one that no action reaches (`rule-covers-nothing`). The change check's `capability` diff
  reports a path that is no longer held to a rule.

## Generated harness (ADR-0009, ADR-0010)

From the matrix, invariants, world and flows, the compiler generates a harness that runs at
every level: the model interpreter, Execution, an MCP client against the generated server,
compiled A2UI views, and adapters.

- **Cell tests**: every (state, action, role) cell is tried from a small-world instance in
  that state.
- **Invariant checks**: after every step.
- **Bounded exploration**: stateful property-based search over action sequences (first
  adapter: Hypothesis). A counterexample is reported as a minimal flow in domain terms.
- **Example flows**: run as written.
- **Parity**: the same test must give the same outcome on every surface.
- **Replay parity**: replaying the events a test produced rebuilds the same projected state
  (ADR-0012).
- **Coverage report**: cells, invariants, views, flows, and unreachable states.

A failing cell test, an invariant violation or a parity failure blocks deployment of that
build. Only tests affected by a change are re-run. Every other test keeps its cached
result, keyed by the hashes of its inputs (ADR-0013). The interviewer turns `undecided` cells and candidate invariants into plain
questions for the expert, so the expert never has to see the matrix.

### Example scenarios (flows)

Flows are the expert's short stories: a starting state, then `do` (action) and `read`
(view) steps with expectations.

```yaml
scenarios:
  - id: no-approve-running
    given: {Experiment: {id: E1, status: running, approved_by: ana, started_at: "2026-11-01"}}
    steps:
      - {actor: {role: approver}, do: approve_experiment, target: E1,
         expect: {denied_by: matrix, reason_shown: true}}

  - id: draft-to-running
    given: {from_world: E-onboarding}
    steps:
      - {actor: {role: pm}, read: {view: Experiment.detail, target: E-onboarding},
         expect: {actions_shown: [], fields_include: [hypothesis, primary_metric]}}   # pm sees no actions
      - {actor: {role: eng}, do: launch_experiment, target: E-onboarding,
         expect: {denied_by: matrix}}
      - {actor: {role: approver}, do: approve_experiment, target: E-onboarding, params: {note: "ok"},
         expect: {state: {E-onboarding.status: approved}, decision_recorded: true}}
      - {actor: {role: eng}, read: {view: Experiment.detail, target: E-onboarding},
         expect: {actions_shown: [launch_experiment]}}
      - {actor: {role: eng}, do: launch_experiment, target: E-onboarding,
         expect: {state: {E-onboarding.status: running}}}

  - id: no-approve-without-guardrails
    given: {from_world: E-bare}
    steps:
      - {actor: {role: approver}, do: approve_experiment, target: E-bare,
         expect: {denied_by: has-guardrails}}
```

A step's actor may be `{role: system}`: what the host does itself, such as recording a platform's
current value or an outside call's result (`Execution.record`). It needs an action whose actor rule
names `system`.

`do` steps run as action calls at the Execution and MCP levels, and as form submissions at
the UI level. `read` steps check what a declared view shows in that state, for that actor.

Scenarios used as an experiment's held-out gold set are kept outside the domain, so they
cannot be edited by the loop they evaluate.

## Purpose

Why the domain exists. The interview opens with this (ADR-0014, ADR-0023). It is written in
the owner's words, with no technical terms. A 3–6 sentence "announcement" written *before*
the domain is built is the test: if it cannot be written, the domain is not understood yet.

```yaml
purpose:
  problem: "Experiments get approved and launched by word of mouth, so nobody can tell later why one shipped."
  success_metric: {name: "decisions with recorded rationale", direction: up,
                   definition: "share of ship/kill decisions with inputs and rationale on record"}
  announcement: >
    Experiments now go through one place. You can see who approved what, why, and on which
    readout. Launching without approval is no longer possible.
```

Metadata only: it is shown in the world map and the change report, and it is the first
interview topic. It never changes behavior.

## Building on a domain (ADR-0063)

A company's declaration can build on a shared domain declaration that holds nothing of one
company (ADR-0063's three layers). `builds_on` names it:

```yaml
builds_on: {domain: ads, version: 3, from: ../atlas/ads.domain.yaml}   # or just `ads@3`
```

`toprope-gaps` compares the two. What this declaration adds to an object the domain declares (a
property, a state, an action on it, an invariant over it) is an `extends-domain` gap signal: it may
belong in the domain. What it declares on its own objects is local and raises nothing. It never
changes behavior: the declaration runs as written, with or without `builds_on`.

## An operator's policy on a domain (ADR-0069)

A policy file holds one operator's own rules on a shared domain, so the domain file stays the same
for every operator. It names the layer it builds on, and adds only what narrows:

```yaml
policy: northwind-agency
version: 1
for: ad-ops@2                  # the layer below: a domain (`domain@version`) or a policy (`policy@version`)
from: ad-ops.domain.yaml       # that layer's file, relative to this one
preconditions:                 # added after the action's own
  propose_budget_change:
    - id: let-it-settle
      check: params.daily_budget <= target.daily_budget or target.days_since_change >= 7
      reason: A raise waits a full weekly cycle after the last change.
invariants: []                 # the operator's own, on the domain's objects
rules: {}                      # outcome rules (ADR-0048): who must approve what
```

- Pass the policy file wherever a declaration goes (`--domain`, a composition member). Loading
  follows `for` down to the domain and gives one declaration; every surface (gate, MCP, shell,
  harness, TLC) sees the combination.
- A policy may not declare objects, properties, actions, transitions, roles, or any other part of
  the domain, and may not reuse an id the layers below declare. Narrowing only removes moves, so
  every invariant the domain's checks proved still holds under any policy. Whether flows still end
  is checked on the combination.
- Policies stack: a client's policy can build on an agency's, by the same rules.
- A refusal from a policy's element names it: `... [policy:northwind-agency/let-it-settle]`, and
  its fix says the policy's owner can change it.

### Settings: what a domain lets an operator choose (ADR-0069 §2, §2a)

A domain opens a knob with a range and a default; its expressions read `settings.<name>`. A matrix
cell may name a boolean setting with `when` (the cell is on when it is true) or `unless`; when the
cell is off it refuses, so a stage the domain declares is optional per operator:

```yaml
settings:
  window_days:  {type: integer, min: 1, max: 30, default: 7, says: Days after purchase a refund is allowed.}
  review_first: {type: boolean, default: false, says: A second person reviews each refund.}
objects:
  Order:
    description: A paid order.
    properties:
      status: {enum: [paid, in_review, refunded]}
      days_since_purchase: {type: integer}
actions:
  refund_order:
    description: Refund a paid order.
    actor: [support]
    target: Order
    preconditions:
      - {id: within-window, check: target.days_since_purchase <= settings.window_days, reason: Too late.}
    event: OrderRefunded
  send_to_review:
    description: Send a refund to review.
    actor: [support]
    target: Order
    event: SentToReview
transitions:
  Order:
    field: status
    matrix:
      paid:      {refund_order: {to: refunded, unless: review_first}, send_to_review: {to: in_review, when: review_first}}
      in_review: {refund_order: refunded, send_to_review: {deny: Already in review.}}
      refunded:  {refund_order: {deny: Already refunded.}, send_to_review: {deny: Already refunded.}}
```

A policy sets a value, or narrows the range, and never widens it; a policy on a policy narrows
again, and ranges that do not meet fail to load, naming both layers:

```yaml
policy: careful-shop
for: refunds@1
from: refunds.domain.yaml
settings:
  window_days: {min: 1, max: 10}     # or a value: `window_days: 3`
  review_first: true
```

- Loading puts each setting's value into the expressions and resolves the `when`/`unless` cells, so
  every surface runs the result unchanged. The declaration's `settings` then shows each value, the
  range still open, and who set it.
- The harness also runs the declaration at the bounds of every range still open (each setting's
  `min` and `max`, both values of a boolean; at most 16 combinations). A finding there begins
  `[settings name=value, ...]`. On a domain alone that means every value an operator may choose;
  under a policy that fixes a value, only that value.

### Observed facts: values read from outside, trusted while fresh (ADR-0069 §3)

A property the host reads from another system (pacing, days since a change) says which action
records it and how long the value may be trusted:

```yaml
objects:
  Campaign:
    description: A campaign whose pacing the host reads from the platform.
    properties:
      pacing_pct: {type: integer, observed: {by: read_pacing, fresh_for: {hours: 1}}}
```

- `by` is an action on the same object whose effects set the property; the host takes it with
  `Execution.record` (a `system` action) when it reads the value. The gate stamps when it was read.
- A precondition or a `check` rule that reads the property when its value is older than `fresh_for`,
  or was never recorded, refuses with code `stale` and the fix "record it again with `<by>`".
- Which query or API call gives the value stays the host's. The declaration says that it is read,
  by what, and for how long it holds.
- The harness starts every example as read just now, and adds one `stale:<action>.<property>` case
  per observed property an action's preconditions read, with that property never recorded.
  It does not yet move a virtual clock past `fresh_for`; TLC does not model freshness.

## A company's binding on a domain (ADR-0071)

A binding names who and where for one company, on a domain or on a policy. It is a separate file
from the policy: a policy says what is allowed and is owned by whoever owns the rules; a binding
changes with reorganizations and migrations, which are not rule changes.

```yaml
binding: shop-a-ops
for: shop-a@1                  # the layer it fills: a domain, or a policy on it
from: shop-a.policy.yaml
roles:                         # who
  support: {team: cs-tier-2}
actions:                       # where
  refund_order: {system: payments-api}
observed:                      # from which source, as `Object.property`
  Order.days_since_purchase: {source: orders-db}
runs_on:                       # down: which running parts carry an action or an object
  refund_order: [payments-api/refund-job, ledger-stream/refund-sink]
  Order: [orders-db]
```

- Every key names something the layer below declares: a role, an action, an observed property.
  Loading refuses any other, and names the ones it could be.
- Every value is the company's own name, opaque to Toprope.
- `runs_on` maps an action or an object to the running parts that carry it, many-to-many: a
  unit may run on several parts and a part may carry several units (`carried_by(b)` gives the
  other direction). Toprope checks only that the unit exists; the parts' names come from the
  company's own map. A whole domain is not bound down yet.
- A binding adds no precondition, invariant, rule, setting or state; loading refuses them and
  points to a policy.
- A binding is the top layer: a policy or another binding cannot build on it.
- `load_domain` on a binding returns the layer it binds; `binding_of(d)` gives its names.
- Bindings hold company names. They live in the company's repository, never in this one.
- **A shared domain's new major (ADR-0071 §4).** When the domain at the bottom of a chain moves to a
  new `version`, every policy and binding above it was checked against the old one. Loading
  refuses and names each layer, with the file whose `for` to change once they are checked; a
  pinned composition moves its `domain` too. A change that keeps the `version` (a new optional
  stage off by default, a setting with a default, a new action) loads under the old pin and the
  harness checks it again. Count a change as a new major when a scenario or an invariant check of
  a layer above would no longer pass unchanged.

## Handoffs

A typed request from this domain into another domain's **published interface** (ADR-0022).
The handoff names an action of the other domain, and maps its params from this domain's
state with expressions. The compiler checks the mapping against the other domain's interface,
so a major bump there breaks the handoff at compile time.

```yaml
handoffs:
  deliver_approved_version:
    when: {action: approve_version, outcome: ok}       # fires after this action succeeds
    to:   {domain: domain-delivery, interface: "1.x", action: request_delivery}
    params:
      domain_id: target.domain_id
      version: target.number
      environment: "'staging'"
      approver: actor.id
    target: "target.domain_id + ':' + target.number"   # id of the request in the receiving domain
```

How a handoff runs (docs/semantics.md step 12):
- It is sent from an **outbox after the sender's action is appended**. It never blocks or
  rolls back the sender's action.
- The command in the receiving domain names its `target` (an expression, as with `params`).
  Its actor is the `system` actor `handoff:<sender domain>.<name>` (ADR-0026), acting on behalf of the person who
  caused the sender's action (that person's principal, if an agent acted). Its idempotency
  key is `<handoff name>:<sender event id>`, so retries never deliver twice.
- The receiving action must allow `system` in its actor rule. It is then evaluated like any
  other command, with all the receiver's rules.
- The outcome is recorded in both stores, linked by the handoff id (ADR-0024: the
  receiver's events carry it as `causation`; the sender records `HandoffDelivered`,
  `HandoffDenied` or `HandoffFailed`). A denial becomes a
  `HandoffDenied` event in the sender's domain, which the sender's own rules and proposals
  can react to.

A system of domains is declared in a **composition file** (ADR-0026). Domains compose and
never inherit: they connect only through published interfaces.

```yaml
# self.composition.yaml
composition: toprope-self
version: 1
members:                       # key = the member's declared `domain` name
  domain-authoring: {declaration: authoring.domain.yaml, interface: 1}   # published major
  domain-delivery:  {declaration: delivery.domain.yaml,  interface: 1}
wiring:
  - {from: domain-authoring.deliver_approved_version, to: domain-delivery.request_delivery}
```

Compiling a composition checks:
- every member
- that every handoff is wired exactly as it declares
- each wire's contract against the receiver's published major

A company's composition pins the shared domain each member was checked against (ADR-0071 §3).
The member's `declaration` may then be the domain, or the company's policy or binding on it:

```yaml
composition: shop
version: 1
members:
  refunds: {declaration: shop.binding.yaml, interface: 1, domain: refunds@1}
```

Loading follows the chain down and refuses it when it ends at another domain or another major,
naming the version to check the member's layers against. A member running from a commit is not
compared: its version is the commit's number. A unit the shared domain lacks is added in a
company-local domain that `builds_on` it (ADR-0063).

At runtime, a receiver accepts only the handoffs wired to each action. Any other handoff is
`denied: actor`. The composed world map joins the members at the wires, so path questions
cross domains.

## Approvals

An action may need several people to approve it before it applies (ADR-0015, ADR-0066 §2): a
number of people holding one role, one person from each of several roles, or both.

```yaml
actions:
  ship_experiment:
    description: Ship the winning variant.
    actor: [approver]
    target: Experiment
    approvals: {count: 2, from_role: approver, distinct: true}
  start_recall:
    description: Start the recall.
    actor: [quality, legal]
    target: Recall
    approvals: {from_each: [quality, legal], within: {hours: 48}}
```

Each call that does not complete the approvals appends an `ApprovalRecorded` event to the
object's stream and returns `pending`; the object does not change. The call that completes them
applies the action as a normal command (docs/semantics.md step 7). Its event lists the approvals
in `approved_by`. Rules:
- **What counts.** The call must pass every other check first: the actor rule, `requires: human`,
  the matrix, the outcome rules, the preconditions and the invariants. Its approval counts for
  `from_role` if the caller holds it and the count is not yet met, and for the first role of
  `from_each` the caller holds that no one has covered yet. A call that would count for nothing is
  `denied: approvals`, and says what is still needed.
- **People, once.** An agent's approval is its principal's. One person approves an action once, so
  one person holding two roles cannot cover both. `distinct: false` is refused.
- **The same command.** An approval counts only toward a call with the same params.
- **Reset.** Any change to the object resets the approvals, and so does applying the action. With
  `within`, an approval older than that no longer counts.
- **Checks.** The harness checks that each approval but the last is `pending` and changes nothing,
  that the last applies the action, that a second approval by the same person does not count, and
  that a change in between resets them. The TLA+ export leaves an action with approvals out, names
  it, and writes a `left-out` signal (ADR-0063).

## Quantifiers and reverse references (ADR-0059)

A check can range over a list, usually a many-link, and read the objects that point here (a
fragment of two actions' `preconditions`):

```text
preconditions:
  - id: every-source-healthy
    check: "count(target.reads) > 0 and all(target.reads, t, t.state == 'healthy')"
    reason: A segment is published only from healthy tables.
  - id: no-published-reader                       # on a Table
    check: "count(referrers('reads'), s, s.stage == 'published') == 0"
    reason: Published segments still read this table.
```

- `all(XS, x, P)`, `any(XS, x, P)`, `count(XS, x, P)`: `x` is bound in `P` only. It is a bare name, not
  a root and not bound outside. An empty list gives `true`, `false`, `0`. A null list, or a `P` that is
  not a boolean, fails closed.
- `sum(XS, x, E)` adds the number `E` of every item, and `sum(XS, x, E, P)` of the items where `P` holds, so a total can be
  limited (ADR-0077): `sum(target.account.campaigns, c, c.budget - c.morning) + params.change <= 5000`. An empty list gives `0`, an
  object the list names twice is added once, and decimals count as they are written, in a sum and in `+`, `-` and `*` (`0.1 + 0.2` is `0.3`). A null list or an `E`
  that is not a number fails closed.
  - The declaration check (`toprope-run check`) warns when no action changes a property the sum reads (`sum-never-moves`): the sum
    would never move.
  - It has no calendar day: "today" is a property the domain holds. It is not for a binding's `done`.
  - Behind a proxy, sum over `referrers('LINK', OBJECT)` rather than over a list some object keeps
    (`target.account.campaigns`): an object made in the console is in no kept list. A field of the server's answer named as a link to
    one object, with the id of one recorded here (`account: A-1`), is recorded as that link, whether or not a rule adds anything up. A name, or
    a list for a link to many, leaves the link as it was.
  - `before_sums: true` in the binding's `sync` of a type reads its whole list before each call whose rules add up its objects, in a
    `<tool>_batch` too, so a long list and many calls ask the server a lot. When the list cannot be read whole, or a row does not name a recorded object by the link the sum goes by, nothing is
    sent: give the linked type a `sync` too. Without it a sum holds what was last recorded; `toprope-proxy --check` warns of that. It reads for `sum()` only, not for
    `count`, `any` or `all`. The list is trusted as
    the server gives it, even if it lags. An object the server no longer lists still counts, so a rule that asks for a *minimum* total may
    count one that is gone. A reaction's `when` is decided on what is recorded.
- When the list is a many-link and an object it names is not recorded, all four refuse, whatever the
  others say: the one left out may be the one that breaks the rule (ADR-0077). The refusal names it to one who may read it
  (one by an actor's `where` does not). Behind a proxy, `toprope-proxy --sync` records it, if the binding's `sync` has its type.
  So an invariant over the objects of a list also refuses to create one the list already names: create it first, then list it. `count(XS)`, without a predicate, still counts only
  the recorded ones, so it fits "at least one"; for "at most", write `count(XS, x, true)`.
- `referrers('LINK')`: the objects whose `LINK` names the object the check is about. `LINK` must point
  to its type. `referrers('LINK', OBJECT)` asks the same of another object, such as `referrers('account', target.account)`; it
  refuses when that object is null or not recorded (ADR-0077). An action that creates an object cannot ask it of `target`, which is not made yet (`referrers-on-create`). Not allowed in invariants (`referrers-in-invariant`): an invariant over other objects is
  a cross invariant, which needs a reservation.
  It finds only recorded objects, and cannot tell that one is missing.
- Linked objects and referrers are read as they are at that moment, with no isolation (ADR-0015).
- `subset(A, B)` and `same(A, B)` compare lists of strings or numbers.
- `hours_since(T)` and `minutes_since(T)` are fractional, like `days_since(T)`.
- TLC leaves these out, and the export names them (ADR-0043). In the joint model (ADR-0060 §3) it models `referrers()`, of the target or of
  another object, and the quantifiers, over paths of several links too. A limit over a total that is only a precondition gives TLC nothing to
  check: also write the total as a cross invariant, as `tests/joint/budget-account.domain.yaml` does.

## Operations (ADR-0060)

An operation is one request that writes several objects in order, such as a booking held in one
store and confirmed in another. Each step is an ordinary command on one object, through the whole
gate. Nothing is rolled back.

```yaml
operations:
  place_booking:
    description: Hold the seat, then confirm the booking.
    actor: [customer]             # the roles that may start it
    params:
      seat: {ref: Seat}
      booking: {ref: Booking}
    steps:
      - do: hold_seat             # an action that names `system`: the worker takes every step
        target: params.seat       # an expression over `params`: the step's target id
      - do: confirm_booking
        target: params.booking
        params: {}                # the step's params, each an expression over `params`
    retries: 1                    # a failed step is tried again at most this often (default 0)
    resume: true                  # a stopped run may be taken up again (default false)
```

- **Runs and keys.** A run has an id, and step k goes with the idempotency key `op:<run>:<k>`.
  `Execution.run_operation(credentials, name, params, run_id)` checks that the caller may start
  the operation, then takes the steps in order as `system`. Calling it again with the same
  `run_id` resumes the run: a step already written returns its stored outcome and is not applied
  twice.
- **What the harness explores at each step:**
  - *written*: the step is admitted and appended;
  - *refused*: the gate refuses the step, and the run ends;
  - *failed*: the write did not happen. The step is tried again while `retries` allows, and then
    the run ends;
  - *stopped*: the step is written, then the worker stops. With `resume: true`, the run can be
    taken up again from the next step.
- **Settled states.** A run is running from its start until it ends or stops. A state with no
  running run is settled. Cross invariants are checked in settled states.
- **Validation:**
  - each step's action exists and acts on an existing object;
  - each step's action names `system`;
  - each step's target and params read only `params`;
  - the operation's roles are declared.
- In the explorer, the `system` actor takes no action on its own: it acts as an operation's
  worker. So a step's action cannot be taken outside its operation.

### A step that fans out (ADR-0066 §3)

A change that must reach every object of a set, known only when the run gets there, is one step
with `for_each`:

```yaml
operations:
  pull_from_shelves:
    description: Approve the pull, then pull the lot in each store that stocked it.
    actor: [quality]
    params: {recall: {ref: Recall}}
    steps:
      - do: approve_pull
        target: params.recall
      - do: pull_lot
        for_each: "referrers('stocked')"   # read from the object `from` names, when the step is reached
        from: params.recall
        target: item                       # each item in turn; `item` is its id
```

- **Items.** `for_each` is evaluated with `target` bound to the object `from` names, as it is
  when the step is reached. It gives a list of objects or ids. The step is taken once for each,
  in that order, with `item` bound in `target` and `params`. A `from` that names no object refuses
  the run (`invalid-command`).
- **An object that is not recorded** (ADR-0078). When the list names an object that is not recorded here, or
  is of another type, the step is refused before its first item (`not-recorded`), and the refusal names
  it. Record it (`toprope-proxy --sync`) and run the operation again with the same `run_id`: it goes on.
  Ids written out (a param, a list in the expression) are checked where they name objects: where `item` is the
  step's target, or the param is a `ref`. Behind a proxy, an action that calls the server reads its object
  first, so such an id need not be recorded yet. When the examples leave out an object a list names, the harness warns (`fan-out`) and
  TLC says `checked in part`.
- **`referrers()` gives the recorded objects only.** Nothing here names one that is not, so nothing can
  warn of it. Where another system keeps the list, sync it first.
- **Keys.** Each item's command has the key `op:<run>:<k>:<item>`. A resumed run skips the items
  already written, and applies none of them twice.
- **Stops.** The run stops at the first item that is not admitted, as at a step. An empty set
  passes the step.
- **Checks.** The joint explorer and TLC take each item as a step the run can stop after, be
  refused at, or fail, in the order the world's objects are declared (the store's order). TLC
  models a step whose `from` is a param naming one object; another `from` leaves the operation
  out, with a `left-out` signal (`tla:fan-out-from`).
- **Validation.** `for_each` and `from` go together, and `item` is read only in a step with them.

## Cross invariants, checked (ADR-0060)

An invariant with `scope: cross` and no `enforced_by` is checked by the harness's exploration and
by TLC. The gate does not guard it, because one command cannot hold a rule across objects
atomically. It may read other objects through links, `referrers()` and the quantifiers.

```yaml
invariants:
  - id: held-seat-is-booked
    on: Seat
    scope: cross
    check: "target.status != 'held' or any(referrers('seat'), b, b.status == 'confirmed')"
    reason: A held seat has a confirmed booking.
    within: 0           # how many consecutive explored states it may be broken (late observers)
```

With `enforced_by` (a reservation), a cross invariant stays M0b.

In that joint model a **reaction** is queued when its `when` becomes true, and delivering it is
its own move, so a reader can be late, and deliveries can come in any order. A second delivery is
not a move, because its key makes it a no-op. A **timer** fires as a move once per entry of an
object into its `in_state`. The `within` of a cross invariant states how late a reader may be.
An observer is an object holding the copy it read, refreshed by a reaction or a timer (see
`tests/joint/late-view.domain.yaml`). TLC models them too, with the same moves (ADR-0061 §2).

The harness explores a declaration with operations or cross invariants as one joint model,
breadth-first (ADR-0060 §3): its report's `exploration` gives the depth, the distinct states and
the shortest counterexample. See `examples/two-stores/`.

## Operations (ADR-0060)

An operation is one request that writes several objects in order, such as a booking held in one
store and confirmed in another. Each step is an ordinary command on one object, through the whole
gate. Nothing is rolled back.

```yaml
operations:
  place_booking:
    description: Hold the seat, then confirm the booking.
    actor: [customer]             # the roles that may start it
    params:
      seat: {ref: Seat}
      booking: {ref: Booking}
    steps:
      - do: hold_seat             # an action that names `system`: the worker takes every step
        target: params.seat       # an expression over `params`: the step's target id
      - do: confirm_booking
        target: params.booking
        params: {}                # the step's params, each an expression over `params`
    retries: 1                    # a failed step is tried again at most this often (default 0)
    resume: true                  # a stopped run may be taken up again (default false)
```

- **Runs and keys.** A run has an id, and step k goes with the idempotency key `op:<run>:<k>`.
  `Execution.run_operation(credentials, name, params, run_id)` checks that the caller may start
  the operation, then takes the steps in order as `system`. Calling it again with the same
  `run_id` resumes the run: a step already written returns its stored outcome and is not applied
  twice.
- **What the harness explores at each step:**
  - *written*: the step is admitted and appended;
  - *refused*: the gate refuses the step, and the run ends;
  - *failed*: the write did not happen. The step is tried again while `retries` allows, and then
    the run ends;
  - *stopped*: the step is written, then the worker stops. With `resume: true`, the run can be
    taken up again from the next step.
- **Settled states.** A run is running from its start until it ends or stops. A state with no
  running run is settled. Cross invariants are checked in settled states.
- **Validation:**
  - each step's action exists and acts on an existing object;
  - each step's action names `system`;
  - each step's target and params read only `params`;
  - the operation's roles are declared.
- In the explorer, the `system` actor takes no action on its own: it acts as an operation's
  worker. So a step's action cannot be taken outside its operation.

## Cross invariants, checked (ADR-0060)

An invariant with `scope: cross` and no `enforced_by` is checked by the harness's exploration and
by TLC. The gate does not guard it, because one command cannot hold a rule across objects
atomically. It may read other objects through links, `referrers()` and the quantifiers.

```yaml
invariants:
  - id: held-seat-is-booked
    on: Seat
    scope: cross
    check: "target.status != 'held' or any(referrers('seat'), b, b.status == 'confirmed')"
    reason: A held seat has a confirmed booking.
    within: 0           # how many consecutive explored states it may be broken (late observers)
```

With `enforced_by` (a reservation), a cross invariant stays M0b.

The harness explores a declaration with operations or cross invariants as one joint model,
breadth-first (ADR-0060 §3): its report's `exploration` gives the depth, the distinct states and
the shortest counterexample. See `examples/two-stores/`.

## Cross-aggregate invariants and reservations

An invariant across objects that the gate must enforce declares `scope: cross` and names the
reservation that enforces it (ADR-0015). Without `enforced_by`, it is checked, not enforced (above). A reservation is a small generated aggregate, keyed by an expression. An
object holds a claim for as long as it stays in the listed states.

```yaml
invariants:
  - id: one-running-per-surface
    on: Experiment
    scope: cross
    enforced_by: running-slot
    check: "true"       # the reservation enforces it; the check documents intent
    reason: At most one experiment runs on a surface at a time.

reservations:
  running-slot:
    on: Experiment
    key: target.surface
    while_in: [running]
    capacity: 1
```

Rules (ADR-0062 §2):
- Each key is a stream of its own (`reservation:<id>:<key>`). Every command that claims, releases
  or blocks appends to it at the version it read, so two commands on one key cannot both pass on
  a stale read. The reservation's stream is written before the object's. If the object's append
  loses, what the command did to the reservation is undone.
- A command moving an `on` object into `while_in` claims its key, and is refused
  (`reservation`) when the key is full or closed. Moving it out releases the claim, and changing
  the key moves it. An object loaded (seeded) in `while_in` holds its claim.
- `capacity` defaults to 1. `capacity: null` allows any number.
- `blocks` lists actions on the object whose id is the key. Such an action is refused
  (`reservation`) while any claim is held, and otherwise **closes** the key to new claims:

```yaml
reservations:
  on-loan:
    on: Loan
    key: target.book          # a link: the key is the linked object's id
    while_in: [active]
    capacity: 1
    blocks: [withdraw_book]   # a book on loan is not withdrawn
```

- `enforced_by` names a reservation, and is only valid on `scope: cross`. The invariant's
  `check` is still checked by the harness and TLC.
- In the TLA+ export (joint model), a key's claims are derived from the objects' stages and
  guard the moves. A key closed by `blocks` is not modeled, and is named. See
  `examples/library/`.

## Timers

A timer issues an action as the `system` actor when an object has been in a state for a
while (ADR-0015, implemented by ADR-0059). Deadlines are timers that fire a "deadline passed"
action.

- **Validation.** The fired action must act on `on` and list `system` in its actor rule. It may not
  need a param, and its cell in `in_state` may not be `n/a`.
- **Firing.**
  - A timer fires once for each entry into `in_state`, when the execution **ticks**:
    `Execution.tick()`, or `toprope-run tick` (once, or `--every SECONDS`).
  - The action goes through the whole gate. A refusal is recorded, and is the timer's answer for
    that entry.
  - A deployment schedules the tick.

```yaml
timers:
  end-after-planned-days:
    on: Experiment
    in_state: running
    after: {field: planned_days, unit: days}   # or a fixed {days: 14} / {hours: 6}
    do: end_experiment
```

A scenario step to move the harness's virtual clock (`- {advance: {days: 15}}`) is defined, and
not built yet. Firing is tested on the execution, with its clock.

## Reactions (ADR-0059)

A change to one object issues an action, as `system`, on each object related to it:

```yaml
reactions:
  hold-readers:
    on: Experiment
    when: "new.status == 'stopped'"       # became true with this change: `old` is the state before
    to: "referrers('guardrails')"         # or a link of `on`
    do: pause_experiment
```

- It fires when `when` **becomes** true (false for `old`, true for `new`), after the change is
  appended.
- Each object `to` reaches gets its own command, through the whole gate. Its key names the
  reaction, the change and the object.
- Nothing is rolled back: a refused reaction is recorded as a refused attempt.
- A reaction's command may trigger reactions, to a depth of 3. Beyond that, an attempt
  `reaction-depth` is recorded.
- When `when` ranges over an object that is not recorded (ADR-0077), after the change,
  the reaction does not run, and an attempt `ReactionUndecided` on the changed object says which type was
  missing. Nothing takes it again. A held reaction stays held until it can be told.
  A `when` that could not be told before the change counts as not true then, so the reaction may run a second time.
- An object the link `to` names that is not recorded here, or is of another type, is not reached (ADR-0078). The
  action is taken on the others (behind a proxy, also on one it can read from the server), and an attempt `ReactionUnreached` on the changed object says which type was missing.
  Nothing takes it again.
- `do` acts on the type `to` reaches, lists `system`, and needs no param.

## Functions

Typed, pure computations that do not belong in generated code, such as a sample size or a
statistical readout (ADR-0015). They are implemented outside the declaration (by a person
or an agent) and must pass their declared examples as contract tests. Checks and effects
call them by name.

```yaml
functions:
  sample_size:
    description: Users per variant for the minimum detectable effect.
    inputs: {baseline: {type: number}, mde: {type: number}}
    output: {type: integer}
    examples:
      - {in: {baseline: 0.1, mde: 0.02}, out: 3623}
```

Usage in a check: `"count(target.variants) * sample_size(target.baseline, target.mde) <= target.traffic"`.

Functions may be called in actor relations, preconditions, effects and invariants (steps
4–10), and while computing allowed actions for views. So they must be pure, deterministic
and fast. They may not read the store, the clock or the network: pass `now()` in as an input
if needed.

## Kernel services (ADR-0028)

An action may call a **kernel service**, and name the action that receives its result. This
is how a domain does real work without hand-written glue, so a regenerated domain still
works. The catalog is the kernel itself (ADR-0027):

| Service | Inputs | Result (besides `ok`, `error`) |
|---|---|---|
| `validate` | `declaration` | `errors`, `warnings`, `summary` |
| `compile` | `declaration` | `objects`, `actions`, `elements`, `summary` |
| `check_composition` | `composition` | `issues`, `summary` |
| `run_harness` | `declaration` | `findings`, `cells_covered`, `unreachable`, `summary` |
| `world_map` | `declaration` | `undecided`, `unreachable`, `edges` |
| `read_source` | `source` | `chunks`, `local_only` |
| `fetch_source` | `source` | `sha256` |
| `search_sources` | `query` | `refs` (redacted; local-only never served) |
| `stage_questions` | — | `stage`, `bundle`, `questions` (the current stage's bundle, ADR-0025) |
| `propose_element` | `path`, `value` (JSON), `source` | `issues`, `summary`: always `proposed`, citing a real chunk (ADR-0037) |
| `record_answer` | `question`, `answer`, `decisions` (JSON) | `ref`: the owner's words; decisions become proposed elements citing it |
| `confirm_element` | `paths` (or `all`), `approver` | `confirmed`: the calling person must be the approver |
| `skip_stage` | `stage`, `reason` | `skipped` |
| `commit` | `declaration` | `id`, `seq`, `content`, `created`, `parent`, `interface`, `to_review`, `last_approved` (ADR-0029) |
| `cite_evidence` | `domain`, `commit`, `kind` (`interview`, `source`, `check`, `event`, `approval-run`), `ref` | `strength` (`pointed`, `ran`, `observed`, `approved`): the ref must resolve (ADR-0041; [`commits.md`](commits.md#evidence-adr-0041)) |
| `diff` | `domain`, `from`, `to` | `changed`, `added`, `removed`, `to_review` |
| `checkout` | `domain`, `commit`, `declaration` | `content` (loads a commit into a working copy, ADR-0032) |
| `change_check` | `domain`, `commit` | `passed`, `errors`, `warnings`, `failing`, `summary` (recorded on the commit, ADR-0009) |
| `approve_commit` | `domain`, `commit`, `approver` | `approved`, `main` (merges into `main` and tags it, ADR-0033) |
| `preview` | `domain`, `commit` | `build`, `harness_ok` |
| `deploy` | `domain`, `commit`, `approver` | `deployed` (under the fixed floor, ADR-0022, ADR-0029) |
| `probe` | `domain`, `commit` | `passed`, `summary` (the deployed commit in use: its build, its scenarios at the execution level, every object in the deployed store against every invariant; recorded as the `probes` check) |

`changed`, `added`, `removed` and `to_review` are lists of element keys: a reply param that
receives one is `{type: string, many: true}`. `approve_commit` and `deploy` record a person's
decision: the kernel refuses them unless the action that called them was taken by that person
(the `approver`), so no declaration can make an agent, the system or the kernel approve or
deploy.

```yaml
actions:
  check_version:
    description: Check a domain version.
    actor: [owner]
    target: DomainVersion
    effects:
      - call: run_harness
        with: {declaration: target.declaration}    # inputs: expressions on the resulting state
        reply: record_harness_result
  record_harness_result:
    description: Record the harness result of a version.
    actor: ["external:kernel"]                      # only the kernel replies
    target: DomainVersion
    params: {ok: {type: boolean}, findings: {type: integer}}
    effects:
      - set: {target.harness_ok: params.ok, target.findings: params.findings}
```

Rules:
- **The call.** It is appended with the action, as an `EffectRequested` outbox event, and
  runs after the append (`docs/semantics.md` step 12). A failure never blocks the action.
- **The reply.** It is a command from `external:kernel` to the `reply` action on the same
  object, keyed by the effect id, so it is applied at most once. It goes through the matrix,
  preconditions and invariants like any other command.
- **A late reply is recorded, not applied.** If, after the call, someone other than the
  kernel (a person, an agent, a handoff) moved the object out of the state it was called in,
  the reply is refused with `late-reply`; its result stays in the outbox record. Another reply
  of the same action may move the object without making its siblings late. The model level
  (harness, TLC) still treats a reply as any action, so it finds what a missing guard allows;
  this is the runtime's backstop for it (#139, #140).
- **Every field, every time.** A result always has every field: `ok`, `error` (`""` when
  ok), and the service's fields, with defaults when it failed. A failed call (including
  inputs of the wrong type) still replies, so the declaration decides what a failure means,
  usually with a gate on a later action.
- **Compile-time checks.** The service exists; its inputs are all mapped and no others; the
  reply exists, targets the same object type and allows `external:kernel`; the reply's
  params are fields of the result, of the same type. An action is either for
  `external:kernel` or for others, never both.
- **A reply may create** the object a service names (ADR-0029): `commit` returns an `id`, and
  a reply with `creates:` makes the Commit with that id. It runs only on success. If the
  object exists already (the working copy was unchanged), nothing is created and that is not
  an error.
- **Testing.** In scenarios, the kernel's results are ordinary steps:
  `{actor: {external: kernel}, do: record_harness_result, target: V1, params: {ok: true, findings: 0}}`.

## External events

An inbound event (a webhook, for instance) is an action whose actor is an `external:<source>`
system actor (ADR-0015). It goes through the same matrix, preconditions and invariants.
The action's actor list holds only external actors, and the action must appear in that
source's `actions`. Mixing external and human actors in one action is a compile error:
declare two actions instead.

```yaml
external:
  flags:
    description: The feature-flag service.
    actions: [record_rollout_finished]

actions:
  record_rollout_finished:
    description: The flag service reports a rollout completed.
    actor: ["external:flags"]
    target: Experiment
```

## Actors and agents (runtime, not declared)

People, agents and system actors come from the `Identity` port (ADR-0016). Two actor names
are reserved and are not roles: `system` (timers, handoffs and fixtures) and
`external:<source>`. Actor rules may name them directly. Agents act
`on_behalf_of` a person with a **grant** (actions, targets, expiry), which is issued at
runtime, not in the declaration. The declaration controls agents with `requires: human` and
with actor rules: an agent must satisfy the rule both for itself and for its principal.
A check or an effect can read `actor.principal` (`id`, `kind`, `roles`, `role`): the person an
agent acts for, or the actor itself when it is not an agent. Record and compare
`actor.principal.id` to say "not the proposer, nor the proposer's agent" (ADR-0041).

## Read visibility (ADR-0042)

Who may *read* what, beside who may *do* what. Defined now so it is reviewed before any surface
depends on it; the kernel refuses it until M0b, when the query tools let agents read history.

```yaml
objects:
  Readout:
    description: Metric results of an experiment after its planned duration.
    read: [pm, analyst, approver]          # who may read a readout at all
    properties:
      primary_delta: {type: number}
      guardrail_regressed: {type: boolean, read: [analyst, approver]}   # and this field
```

- `read` on an object type lists the roles that may read its objects; on a property, the roles
  that may read that property. Without `read`, every role may read, as now.
- It applies to every surface that reads: the MCP read tools, the command line's `get` and
  `history`, the query tools and the guide's examples. An object an actor may not read is
  reported as not found (like an action whose existence is hidden, ADR-0021); a property it may
  not read is left out.
- An agent must satisfy it both for itself and for its principal, like an actor rule.
- It limits what is shown, never what is checked: the gate, invariants, the harness, `system`
  and `external:kernel` read everything.

## Representation layer (ADR-0008)

Representation lives in separate files. It compiles against the **domain interface**, not
the domain source. The domain interface is the list of objects, fields, links, actions,
params and glossary terms produced by compiling the domain.

**Interface versioning.** The compiler derives the interface version from the diff of
each domain change:
- removing or renaming an element is **major**
- adding an element is **minor**
- changing only text (description, reason, glossary wording) is **patch**.

Each element also has its own content hash. Representations target a major range. A view
is rebuilt only when an element it references changed hash, and unaffected views are
reused.

Layers resolve in order: schema defaults → base (domain author) → host overlay.

`toprope-shell` reads a base representation's `views` (list and detail) and `forms`, and
reports the rest as not used yet ([`shell.md`](shell.md#a-base-representation), ADR-0068 §3).

```yaml
# experiment.representation.yaml  (base, written by the domain author)
representation: experiment-ui
version: 7
targets: {domain: example, interface: "1.x"}     # re-validated on every domain change
views:
  Experiment:
    list:   {columns: [name, status, primary_metric], group_by: status, sort: -started_at}
    detail:
      sections:
        - {title: Design, fields: [hypothesis, primary_metric, guardrails, planned_days]}
        - {title: Result, fields: [readout]}
      actions: [approve_experiment, launch_experiment]  # which appear, in this order
    board:  {by: status}
forms:
  approve_experiment: {fields: [note], confirm: "Approve this experiment for launch?"}
```

```yaml
# acme.overlay.representation.yaml  (host overlay)
overlay: acme
extends: {representation: experiment-ui, version: "7.x"}   # base versions this overlay accepts
targets: {domain: example, interface: "1.x"}             # re-validated like the base
components:                                  # host components registered in the renderer catalog
  AcmeMetricChart: {package: "@acme/toprope-ui", props_from: [Readout]}
aliases:                                     # host wording, mapped to glossary terms
  readout: "Result review"
views:
  Experiment:
    detail:
      sections:
        - {title: Result, component: AcmeMetricChart, fields: [readout]}   # merged by title
```

Rules:
- A representation, base or overlay, may reference only what is in the domain interface.
  A broken reference fails the build when the domain, the base or the overlay changes.
- **Merge semantics.** Maps merge key by key. Keyed lists merge by key: `sections` by
  `title`, `columns` and `fields` by name, `actions` by name. An overlay entry with a
  matching key replaces that entry, and new keys are appended. To replace a whole list,
  write `{replace: [...]}`. In the example above, the overlay replaces only the *Result*
  section, and *Design* is kept.
- An overlay names the base versions it accepts. A base change outside that range, or one
  that breaks the overlay's references, fails the overlay's build. It never renders stale
  views.
- Host components receive data, labels (with aliases applied) and the currently allowed
  actions through the domain interface. They act only through Execution, and cannot add
  actions, rules or fields.
- Wording changes are declared as `aliases` of glossary terms. The compiler cannot inspect
  inside host components, so text hardcoded in a component is the host's responsibility and
  is **not** checked (ADR-0008).
- Declared views compile deterministically to A2UI. Undeclared views get schema defaults.
  Ad-hoc screens are composed by an LLM from the catalog and the allowed actions only.

## Open questions

- Should judgment preconditions ("is this hypothesis falsifiable?") be `review` checks
  routed to a role?
- Should `create` effects (creating another object from an action) be added? They are
  rejected for now (ADR-0021).
- In-flight objects across model versions are handled by migration plans (ADR-0018). The
  plan syntax is defined with M0b.
