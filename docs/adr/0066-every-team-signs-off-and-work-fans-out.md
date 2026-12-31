# ADR-0066: Every team signs off, and work fans out to each object it touches

- Link: ① iterate safely (a change waits for the people who must see it), ③ works as built (the
  harness exercises every action a declaration has) · Status: **accepted**, 2026-12-01. The
  researcher asked for the Toprope part of a change flow first: a policy change that each
  affected team must check, then a change in every system it touches, approved by people
  ("제안대로 toprope부터 가자", after the gap survey of 2026-12-01). Drafted by the assistant.
- Implements: ADR-0015's approvals, which were defined and refused until M0b.
- Extends: ADR-0060 (operations), ADR-0010 (the generated harness).

## Context
A declaration of a real seam between teams showed three things Toprope cannot do or check yet.
It was written outside this repository, in another domain.

1. **The harness skips actions on objects without a transition matrix.** It generates cases only
   for actions whose object has a matrix. An action on any other object is never run, so a
   mutant that drops its role or skips its effect survives. TLC then found a one-step break the
   harness had missed. This is "harness gap" in TLC's verdict.
2. **A string param that must name one of the actor's roles is never satisfied.** The harness
   tries strings and actor ids, never role names. So a precondition such as
   `params.owner_team in actor.roles` refuses every case, and the action's effects go unchecked.
3. **One approval at a time.** `requires: human` lets one person act, but a change that each of
   several teams must confirm cannot be said. ADR-0015 specified `approvals` (count, role,
   distinct people, bound to the object's version) and left it unbuilt.
4. **An operation has a fixed number of steps.** A change that must reach every object of a set,
   such as each system it touches, cannot be an operation: the set is known only when it runs.

The first two are general, and so are the last two (ADR-0059 §1). A permit signed by several
offices, a recall sent to every store that stocked a lot, a release reviewed by each owner: each
is an approval by several roles, or work over a set.

## Decision

### 1. The harness exercises every action
- **Actions on an object with no matrix get cases too.** Each role takes the action on an
  instance:
  - allowed, it must succeed and its effects must hold;
  - refused, it must be refused by the actor rule, `requires: human` or the precondition that
    fails.

  The rest is as for an action with a matrix: param cases, precondition cases, boundary cases.
- **String candidates include the declaration's role names and the string values in its world.**
  A precondition comparing a param with a role, or with a stored string, can then hold. The
  values come from the declaration, so none is invented.

### 2. Approvals (ADR-0015), and one from each role
```yaml
actions:
  start_recall:
    actor: [quality, legal]
    target: Recall
    approvals: {from_each: [quality, legal]}       # one approval from each role
  close_recall:
    actor: [quality]
    target: Recall
    approvals: {count: 2, from_role: quality, distinct: true, within: {hours: 48}}
```
- **A call that does not complete the approvals is recorded, not applied.** It appends an
  `ApprovalRecorded` event to the object's stream and returns `pending`. The call that completes
  them applies the action as a normal command, through the whole gate.
- **What counts as an approval:**
  - The caller passes the action's actor rule.
  - The caller holds the role (`from_role`, or one of `from_each` not yet approved).
  - `distinct` and `from_each` count **people**: an agent's approval is its principal's. One
    person approves once per action, so one person holding two roles cannot cover both.
- **Approvals are bound to the object's version.** Any change to the object resets them, and so
  does applying the action. With `within`, an approval older than that no longer counts.
- **`count` with `from_role`**, and **`from_each`**, may be combined. Both must be met.
- **`requires: human` still applies to each approval.**
- **The harness** checks:
  - each approval but the last is `pending` and changes nothing;
  - the last one applies the action;
  - a second approval by the same person, or one from a role already counted, does not count;
  - a change to the object in between resets the approvals.
- **The joint explorer** treats each approval as a move.
- **The TLA+ export** leaves an action with approvals out, names it, and writes a `left-out`
  signal (ADR-0063).

### 3. A step that fans out over a set
```yaml
operations:
  pull_from_shelves:
    actor: [quality]
    params: {recall: {ref: Recall}}
    steps:
      - do: approve_pull                    # one step, as before
        target: params.recall
      - do: pull_lot
        for_each: "referrers('stocked')"    # read from the object the step names in `from`
        from: params.recall
        target: item                        # each item in turn
```
- **A step with `for_each`** evaluates the expression against `from` when the step is reached. It
  then takes the step once for each item, in the order the store lists them, with `item` bound in
  `target` and `params`.
- **The key of each item's command is `op:<run>:<k>:<item>`.** A resumed run skips the items
  already written, and does not apply any of them twice.
- **The run stops at the first item that is not admitted,** as it stops at a step today.
- **A set that is empty** passes the step.
- **The joint explorer** stops a run after each item, and fails each item, as it does for a step.
- **The TLA+ export** leaves the operation out for now, names it, and writes a `left-out` signal.

## Consequences
- **The schema:** `approvals` moves from M0b to implemented, with `from_each` added; `for_each`
  and `from` are added on a step. The JSON schema and `docs/domain-schema.md` are updated.
- **Examples:** a recall example in an unrelated domain shows both.
- **Built as an umbrella:**
  1. the harness reach (§1);
  2. approvals (§2);
  3. fan-out steps (§3);
  4. the recall example, and the docs.
- **Behaviour change:** declarations that use neither behave as before. The one difference is
  that they get more harness cases, for actions on objects with no matrix. Those cases can find
  breaks that were missed before.

## Rejected
- **Approvals as a separate object each declaration writes by hand** (a Signoff per team). It
  works today, but every declaration would rewrite the counting, the reset on change and the
  rule that one person counts once. That is the gate's job, and ADR-0015 already specified it.
- **A fan-out as a reaction** (a change issues one command per related object). A reaction is
  not a run: it cannot be resumed, stopped or failed, and its items cannot be explored the way a
  run's steps are.

## Update, 2026-12-02
- The TLA+ export now models fan-out steps (§3) whose `from` is a param naming one object: each
  item is a move, as in the joint explorer, in the order the world's objects are declared. Its
  "for now" is over for those; approvals (§2) are still left out (until 2026-12-31, below).
- A TLC "checked" with left-out moves that can change what an invariant reads is reported as
  `checked in part`, which does not pass.

## Update, 2026-12-31
- The TLA+ export now models approvals (§2), so their "for now" is over too. An operation's step, a reaction or a timer that takes an action
  with approvals is still left out and named.
