# ADR-0060: State across objects, operations that write several, and attached implementations

- Link: ① iterate safely (what the harness and TLC can find), ③ works as built (an existing
  implementation checked against its declaration) · Status: **accepted**, 2026-11-28. A user of
  Toprope who checks distributed state asked for five things; the researcher asked for the ADR,
  the spec and the implementation, in the order the assistant proposed ("추천 순서대로 ADR부터 쓰고
  구현까지 진행해줘"). The spec below was set by the assistant under that instruction. Drafted by
  the assistant.
- Extends: ADR-0010 (the harness), ADR-0015 (one command, one aggregate; cross invariants),
  ADR-0043 (TLC as a second oracle), ADR-0059 (quantifiers, `referrers()`, reactions).

## Context
A system whose state is split across stores and services is checked with Toprope's declaration and
harness. One object's matrix, its invariants and the harness's mutants already cover what one
object does. The risk sits between objects and between steps:
- a write reached store A and not store B;
- a worker stopped just before it finished;
- an observer read an old state.

Today none of these can be stated or found:
- **Invariants read one instance.** The harness checks each object alone. The TLA+ export assumes
  instances are independent and reads a linked object from its fixture (ADR-0043).
  `scope: cross` is defined, but refused until reservations exist (ADR-0015, M0b).
- **A command changes one aggregate** (ADR-0015, decision 2). Nothing declares an operation that
  writes several objects in order, so nothing explores it failing between writes.
- **Interleaving is narrow.** Exploration interleaves actors' commands. Timers, reactions and
  late observers are outside it.
- **Only Toprope's own execution is a level.** An implementation the user already has (a pure
  `decide`/`evolve`) cannot be attached and checked.
- **CI output is partial.** CI can run the harness, but its report has no exploration bounds,
  state counts or mutant classes, and TLC's replay lives in a separate tool.

## Decision

### 1. Cross invariants are checked, not enforced
An invariant with `scope: cross` and no `enforced_by` is valid. It reads other objects through
links (read as they are now), `referrers()` and the quantifiers (ADR-0059). Its meaning:
- **Checked** by the harness's exploration and by TLC, in every *settled* state: one where no
  operation is running (§2).
- **Not guarded** by the gate. The gate decides one command on one aggregate (ADR-0015) and cannot
  hold a rule across aggregates atomically. A cross invariant states what the system must keep;
  the harness finds the flows that break it.
- `within: N` (N ≥ 0, default 0) tolerates the invariant being false for at most N consecutive
  explored steps. This is the allowed window for an observer that reads late (§4). It is stated
  in steps, not seconds, because exploration counts steps.
- `scope: cross` with `enforced_by` (a reservation) stays M0b, refused as before.
- `referrers()` is allowed in a cross invariant. The rule `referrers-in-invariant` keeps applying
  to aggregate invariants.

### 2. Operations: one request that writes several objects in order
```yaml
operations:
  place_booking:
    description: Hold the seat, then confirm the booking.
    actor: [customer]              # who may start it; every step is taken by `system`, its worker
    params: {booking: {ref: Booking}, seat: {ref: Seat}}
    steps:
      - do: hold_seat              # a declared action
        target: params.seat        # an expression: the step's target id
      - do: confirm_booking
        target: params.booking
        params: {seat: params.seat}
    retries: 1                     # a failed step is tried again at most this often (default 0)
    resume: true                   # a stopped run may be taken up again (default false)
```
- **Steps.** Each step is an ordinary command: its own aggregate, the whole gate, its own events.
  ADR-0015 holds, and nothing is rolled back. The steps are taken by `system`, the operation's
  worker, so a step's action names `system`. In exploration, `system` takes no action on its
  own, so a step's action is reached only through its operation. Otherwise the shortest
  counterexample would be the action alone, not the failure between steps.
- **Runs.** A run of an operation has an id. Step k is sent with the idempotency key
  `op:<run>:<k>`. Taking a run up again re-sends the same keys: a written step returns its stored
  outcome and is not applied twice.
- **What may happen at each step:**
  - *written*: the gate admits the command and it is appended;
  - *refused*: the gate refuses it, and the run ends `refused`;
  - *failed*: the write did not happen, an injected failure of the store or the network. The step
    may be tried again while `retries` allows; after that, the run ends `failed`;
  - *stopped after*: the step is written, then the actor stops, and the run is `stopped`.
- **Resuming.** With `resume: true`, a stopped run may be taken up again from the step after the
  last one written.
- **Settled states.** A run is *running* from its start until it ends or stops. A settled state
  has no running run, so a stopped run leaves a settled state. That is the point: the gap
  between "A written" and "B written" is visible to every cross invariant.
- **Validation:**
  - each step's action exists and acts on an existing object (not `creates`);
  - every step's action names `system` in its actor rule;
  - `target` and the step's params are expressions over `params` and `actor`;
  - the operation's params are declared as an action's are.
- **Execution.** `Execution.run_operation(credentials, name, params, run_id)` checks that the
  caller may start the operation. It then sends the steps in order as `system`, with those
  keys, and returns each step's outcome. Calling it again with the same `run_id` resumes the
  run. It is not a durable engine: whatever runs the operation calls it again after a stop.
  That can be a worker, a scheduler, or a Runtime or Scheduler adapter such as Temporal
  (ADR-0017 §5).

### 3. The joint model: the harness and TLC see objects together
When a declaration has operations or cross invariants, its exploration and its TLA+ export are
**joint**: every fixture is in one state, and link paths read the live objects.
- **Exploration is breadth-first.** It is bounded by depth and by a number of distinct states,
  never by time. It is deterministic, and its first counterexample is a shortest one. Its moves
  are:
  - every actor's action on every object;
  - starting each operation;
  - each step of a running run with each of its outcomes (written, failed, stopped after);
  - resuming a stopped run.
- **TLC's export adds a variable `runs`** with each run's step, status and tries. Its steps match
  exploration's moves. A cross invariant is checked as `Settled => Inv`, and `within` adds a
  counter per invariant.
- **Each step names itself in `last`,** an operation's step included, and replay takes the same
  steps on the interpreter. A trace is *reproduced* when the replayed steps give the same
  outcomes and the replayed state breaks the same invariant.
- **Declarations without operations or cross invariants are unchanged:** one instance at a time,
  as ADR-0043 checks them.

### 4. Interleaving and observers
- In the joint model, a **reaction** (ADR-0059) is not applied with the change that triggers it.
  It is queued, and delivering it is its own move, so exploration covers it delivered late, out
  of order, or twice (its idempotency key makes the second a no-op that is still checked).
- A **timer** may fire in any state where it is due. Time is abstract here: "due" means the
  object is in `in_state`, and an `after` of 0 or more can have passed.
- **An observer is declared as an object**, not a new construct. It holds the copy it read, and
  an action (a person's, a timer's, a reaction's) refreshes it. How late it may be is the cross
  invariant's `within`.
- **Handoffs between domains** (a composition) are not in this ADR's model. Their delivery order,
  delay and duplication are explored in later work, in the same form as reactions.

### 5. Attaching an implementation
- **The `Surface` interface is public** (`toprope.harness.surfaces`): `seed`, `do`, `state`,
  `allowed`, `events`.
- **`toprope.harness.attach.PureSurface(domain, decide, evolve, …)`** wraps an existing pure
  transition. `decide(command, state)` returns events or a refusal, and `evolve(state, event)`
  returns the next state. No code is generated from the declaration.
- **`toprope-harness --surface MODULE:FACTORY`** adds the level `impl`, built by
  `FACTORY(domain, clock)`. On it run cell tests, invariant checks, parity with the model,
  joint exploration with parity per explored move, and mutants.
- **Mutants of an attached implementation** cannot edit its code. They wrap its surface instead:
  - an admitted command refused;
  - a refused one reported admitted;
  - a state field dropped or changed after a write.

  Each must be killed. A survivor is reported as before.

### 6. Running it in CI
- **Install** from a pinned commit or tag (`pip install "toprope @ git+…@<sha or tag>"`), or a
  wheel built by `uv build`. Tags are cut by the maintainer (AGENTS.md, Releases). TLC's jar is
  pinned and verified by `tools/fetch_tlc.sh` (#279).
- **No network and no LLM.** The harness needs neither, and a test runs it with sockets closed.
- **`toprope-harness --json REPORT`** writes one report:
  - `version`;
  - cell counts;
  - the exploration's mode, bounds, distinct states and shortest counterexample;
  - each mutant with `killed` or `survived` and the finding kinds that killed it;
  - with `--tlc JAR`: TLC's verdict, distinct states, what was left out, and the replay verdict.

## Consequences
- **Schema.** The schema gains `operations` and `invariants[].within`. `scope: cross` without
  `enforced_by` is accepted. `docs/domain-schema.md` describes each, with an example.
- **The kernel.**
  - Cross invariants never refuse a command at the gate.
  - An operation's step is refused or admitted as the same command sent alone.
- **Unchanged.** A declaration without operations or cross invariants explores and exports as
  before, so every existing domain's harness and TLA job is unchanged.
- **The example domain** (`examples/two-stores/`) writes two objects in order. When its worker
  stops after the first write, a cross invariant breaks. Exploration and TLC must both find that
  flow, as a shortest one, and replay must judge TLC's trace reproduced. CI runs it as a seeded
  break in the `tla` job.
- **The interview** does not ask about operations or cross invariants yet. An owner adds them
  through the change loop.
- **Exploration's cost.** The joint model's states are a product, not a sum. The bounds are
  reported, and reaching one is never a pass (ADR-0043).

## Rejected
- **Operations as one atomic command over several aggregates.** The store appends per stream
  (ADR-0015). An atomic multi-write would hide exactly the failure this ADR exists to find.
- **Guarding cross invariants at the gate.** Without reservations, the guard would read objects
  another command is changing. It would refuse correct steps in the middle of an operation and
  admit races.
- **An observer construct with a staleness clock.** An object plus `within` states the same thing
  with what the declaration already has.
- **Hypothesis shrinking for the joint model.** Shrinking gives a minimal flow, but not always a
  shortest one, and its state count is not a bound. Breadth-first search gives both.
