# ADR-0061: Boundary values, reactions and timers in TLC, and handoffs explored across domains

- Link: ① iterate safely (what the harness and TLC can find) · Status: **accepted**, 2026-11-28.
  The researcher asked for the three items ADR-0060 left, as an ADR and then the implementation
  ("남은 세 가지도 ADR부터 써서 진행해줘"). The spec below was set by the assistant under that
  instruction. Drafted by the assistant.
- Extends: ADR-0010 (the harness), ADR-0026 (composition), ADR-0043 (TLC), ADR-0060 (the joint
  model).

## Context
ADR-0060 was done when the `two-stores` break was found by both oracles. It left three gaps, named
in STATUS:
- **No boundary values.** The harness's precondition case for refunds uses 30 days, so an attached
  implementation that is off by one at the 7-day threshold passes every test (#281).
- **No reactions or timers in TLC.** The explorer delivers reactions late and fires timers as
  moves, but the joint TLA+ export leaves both out. A flow that needs one is checked by one
  oracle only.
- **No handoffs between domains in the model.** A composition's handoffs are sent from an outbox
  after the sender's command (ADR-0022). Each member is explored alone, so a handoff delivered late
  or out of order is never tried. For example, a cancel delivered before the create it cancels.

## Decision

### 1. Boundary values at a precondition's threshold
- **Which preconditions.** One whose check is a comparison between a number literal and one
  number: a property of the target, or a param. For example, `target.days_since_purchase <= 7`
  or `params.amount < 500`.
- **The cases.** The planner adds two cases: the value that just passes and the value that just
  fails. For an integer the step is 1: `<= 7` gives 7 and 8, and `< 7` gives 6 and 7. A `number`
  takes the same step.
- **How each case is made.** It starts from an instance where the cell admits the action and every
  other precondition holds, changes only that value, and keeps every invariant. Its expectation is
  computed like any other case. They are cases of kind `boundary`, and they run at every level:
  parity, attached implementations and mutants.
- **When no instance fits.** Nothing is added; this is not a gap. The existing precondition case
  still tests the check. A boundary is an extra case.
- **Out of scope.** A comparison of two paths, or of an expression (`params.qty * 100 <= …`). Their
  thresholds are not single values.

### 2. Reactions and timers in the joint TLA+ export
The joint model gains two variables:
- `pending`, the set of queued reactions `<<reaction, object>>`;
- `fired`, the set of timers fired for an object's current entry into their state, `<<timer, object>>`.

**What every step does to them**, a plain one, an operation's, or a delivery:
- adds the reactions it triggers. A reaction triggers when its `when` is false for the object
  before the step and true after, evaluated as the interpreter does, against the objects after
  the step;
- drops the fired timers whose object left their state.

**Two new moves:**
- `Deliver_<reaction>` takes a queued reaction's action, as `system`, on its object, through the
  same gate (`Do_`/`Can_`, ADR-0060 §3), and removes it from `pending`. A refused delivery also
  removes it and changes nothing else.
- `Fire_<timer>` fires a timer on an object in its `in_state` that has not fired for this entry.

**Replay.** Each move names itself in `last`: `<<"reaction", id, object, outcome>>` and
`<<"timer", id, object, outcome>>`. Replay takes them with the explorer's moves, as for an
operation's.

**What stays out:**
- a `when` that reads `old` through a link;
- a reaction's `to` that names a link to many objects of another type, which is not a single id
  or a list of ids.

They are left out and named, as before (ADR-0043).

### 3. Handoffs explored across a composition
`toprope-harness --composition C --explore-handoffs` explores the members **together**, breadth-first:
- **The state** holds every member's objects, by `<member>:<id>`, and the handoffs queued and not
  yet delivered.
- **Members' moves** are those of each member's own exploration (ADR-0060 §3–4): actions,
  operations, reactions, timers.
- **Queueing.** A move whose command writes a handoff to the outbox queues it, as
  `<<handoff, receiver action, target, params>>`.
- **Delivery.** Delivering a queued handoff is its own move: the receiver's command, as
  `system` with id `handoff:<sender>.<handoff>`, keyed by the handoff id, as `receive_handoff`
  takes it. So a handoff can come late, and two handoffs can arrive in either order.
- **Duplicates.** A second delivery of the same handoff is not a move. Its key returns the stored
  outcome, so it changes nothing.

**Findings**, each with a shortest flow:
- a member's invariant broken (aggregate, or cross in a settled state);
- **a handoff the receiver refuses** (`handoff-refused`). The sender's command was admitted, so a
  refusal means work was asked for and not done. For example, a cancel that arrives before the
  create it cancels. A refusal the owner expects is answered by changing the declaration (a
  receiver action that accepts the early cancel) or the wiring, not by the harness.

It is bounded like the joint exploration (depth, distinct states). It is opt-in, because a
composition's product of states is larger than any member's. The self domains' composition is not
run with it in CI until its bound is measured. TLC does not model compositions yet.

## Consequences
- The harness gains a `boundary` case kind, counted in coverage as `boundaries`. The refunds
  example's off-by-one implementation now fails at 7 days.
- **The joint TLA+ export models reactions and timers.** `late-view` (ADR-0060 §4) becomes a
  seeded break in the `tla` job, found by TLC and the explorer as the same shortest flow.
- **`examples/shop-shipping/`** has a composition of two domains. A cancel overtakes the create it
  cancels. The flow is found as `handoff-refused`. `--explore-handoffs` is documented in
  `docs/harness.md`.
- **Unchanged.** A declaration without reactions or timers exports as before. A composition is
  checked as before unless `--explore-handoffs` is given.

## Rejected
- **Boundary cases for every comparison**, of paths or expressions. Their threshold is not one
  value. Choosing one would add cases that test nothing the precondition case does not.
- **Modeling duplicate deliveries as moves.** The receiver keys a handoff by its id (ADR-0022), and
  a reaction by its key. A duplicate is a no-op by construction. As a move, it would add states
  and no behavior.
- **Running composition exploration by default.** Its state space is the product of its members'.
  Until a bound is measured on a real composition, a default run could stop at the bound and say
  nothing.
