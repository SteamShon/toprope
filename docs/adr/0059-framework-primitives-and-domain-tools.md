# ADR-0059: What the framework provides, and what a domain declares and brings as tools

- Link: ② model is right (what a domain can state), ① iterate safely (what the gate checks), ③
  works as built (what runs without hand-written glue) · Status: **accepted**, 2026-11-28. The
  researcher asked for the draft, the design and the spec, and for the implementation once the
  spec closes ("ADR 초안으로 정리해줘 그리고 설계 제대로 잡아보고 기존 코드랑 기존 설계 대비 스펙
  닫히는지 확인해서 스펙 정해주고 스펙 닫히면은 구현까지 이어가줘"). The spec below was set by the
  assistant under that instruction. Drafted by the assistant.
- Extends: ADR-0010 and ADR-0024 (the check language), ADR-0015 (timers, functions,
  reservations), ADR-0021 (effects), ADR-0051 (sources through ports).

## Context
Two domains hit the same walls within a week, and neither wall was about the domain:

- **M2's paper trading** (the interview, 2026-11-12 to -16): the pending buys' sum, a rule across
  an order and its position, "refreshed today", a share of the position. One was solved
  (multiplication, ADR-0058); the rest were worked around or left out.
- **Data and marketing operations** (a data analytics engineer, 2026-11-25): "when a source table
  breaks, the wrong people get the message". The engineer's knowledge of what *broken* means
  (freshness, row counts against the last run, a schema contract) and what it must stop (the
  segments built from it, the sends that use them) is their domain's ontology. Measuring it is a
  query, run on a schedule.

The researcher's question was where each of these belongs. A rule that lives only in a person's
head, or in code beside the declaration, is not checked before a change and not visible in review.
A framework feature that names one domain's concept (lineage, a 7-day average) is the
framework doing that domain's modeling.

## Decision

### 1. The boundary
- **A domain declares its concepts and rules.** This includes lineage (which object reads which),
  what counts as broken, what a metric means (its window, its table, its formula), the contract a
  table keeps, and what each state stops. All of it is objects, links, stages and rules, written
  in the owner's words through the interview. It is confirmed, versioned and checked like any other
  element.
- **A domain brings its tools.** Measuring is the domain's: a query, a read of an upstream
  system. A tool is bound as a kernel service or behind `toprope-proxy` (ADR-0028, ADR-0052), and
  records what it measured as facts through a reply action. A metric's *definition* is a declared
  object the tool reads, so changing a window from 7 days to 3 is a change the gate checks.
  Pure computations are `functions` (ADR-0015, still M0b).
- **The framework provides what any domain needs to state its rules.** The test is a second,
  unrelated domain: if it needs the same thing, it is the framework's. A framework feature never
  names a domain's concept.

### 2. The framework's primitives (this ADR)
Each was needed by both domains above, and none names either.

1. **Quantifiers over a list.** In the check language:
   - `all(XS, x, P)`: `P` holds for every item of `XS`;
   - `any(XS, x, P)`: it holds for at least one;
   - `count(XS, x, P)`: how many items it holds for.

   `XS` is usually a many-link (`target.sources`), whose items are the linked objects. `x` is a
   name bound inside `P` only; it may not be a root (`target`, `actor`, `params`, `new`) or a name
   bound outside. An empty list gives `true`, `false` and `0`, as in logic, so "every source is
   healthy" holds for no sources: a rule that needs one says `count(XS) > 0` too. A list that is
   null, or a `P` that is not a boolean, fails closed (`EvalError`), as `count()` of a non-list
   does today.
2. **Reverse references.** `referrers('LINK')` is the list of objects whose link `LINK` names the
   object the check is about (the target, or `new`). `LINK` must point to that object's type.
   Its items are read like linked objects, so `all(referrers('reads'), s, s.state != 'published')`
   works.
   - It reads other aggregates as they are at that moment. Forward link reads do the same today:
     no isolation is promised (ADR-0015, decision 2).
   - So it is **not allowed in invariants** (`referrers-in-invariant`). An invariant over other
     aggregates is a cross invariant, which needs a reservation.
3. **List comparison.** `subset(A, B)` (every item of `A` is in `B`) and `same(A, B)` (the same
   items, in any order), for lists of strings or numbers. A schema contract says
   `subset(target.expected_columns, target.columns)`. Null fails closed.
4. **Time below a day.** `hours_since(T)` and `minutes_since(T)`, read like `days_since(T)`:
   fractional, against the execution's clock. "Refreshed in the last 2 hours" is
   `hours_since(target.refreshed_at) < 2`. A calendar day ("today" in a time zone) is not in this
   ADR: a rule says "within N hours" instead.
5. **Timers.** As ADR-0015 and `docs/domain-schema.md` (*Timers*) define them:
   ```yaml
   timers:
     recheck-after-an-hour:
       on: Table
       in_state: healthy
       after: {hours: 1}            # or {minutes: N} / {days: N} / {field: F, unit: hours}
       do: measure_table            # run as `system`, which its actor rule must name
   ```
   - A timer fires once for each entry of an object into `in_state`, once `after` has passed since
     that entry. Its idempotency key names the timer, the object and the stream version at which
     it entered, so a tick that runs twice fires nothing twice.
   - The action goes through the whole gate (matrix, preconditions, invariants). A refusal is
     recorded, as for anyone.
   - It runs when the execution **ticks**: `Execution.tick()`, and `toprope-run tick` (once, or
     `--every SECONDS`). A deployment schedules the tick, which is a cron line or the loop.
   - Validation:
     - `on` is an object with stages, and `in_state` is one of them;
     - `do` acts on `on` and names `system` in its actor rule;
     - its cell in `in_state` is not `n/a`;
     - `after` has exactly one of `days`, `hours`, `minutes` or `field` with `unit`.
6. **Reactions.** New. A change to one object issues an action on the objects related to it:
   ```yaml
   reactions:
     hold-dependent-segments:
       on: Table
       when: "new.state == 'broken'"      # read after the change
       to: "referrers('reads')"           # or a link of `on`, e.g. "source"
       do: hold_segment                   # run as `system` on each object reached
   ```
   - After a command on an `on` object is appended, each reaction whose `when` **became** true
     (false before, true after) issues `do` as `system` on each object `to` names.
   - Each is its own command, through the whole gate, with the idempotency key
     `reaction:<id>:<event id>:<object>`.
   - Nothing is rolled back: a refused reaction is recorded as a refused attempt, and the
     triggering command's outcome is unchanged. Each object stays its own aggregate (ADR-0015,
     decision 2), and no object is created (ADR-0021).
   - A reaction's command may trigger reactions in turn, to a depth of 3. Deeper ones are not
     issued, and are recorded as `reaction-depth`.
   - Validation:
     - `on` is a declared object;
     - `when` reads `new` (and `old`, the state before);
     - `to` is `referrers('L')` with `L` pointing to `on`, or a link from `on`;
     - `do` acts on the object type `to` reaches, and names `system`.

### 3. What stays out
- **Aggregation over history** (a 7-day average). It is a measurement, and the domain's tool
  computes it. The declaration compares recorded facts.
- **Sums over many objects** in one rule ("the pending buys' total"). `count(XS, x, P)` counts
  them. A sum needs `sum(XS, x, E)`, which can follow this ADR in the same form once a domain
  states the rule. It is left out until then (AGENTS.md: no speculative extensions).
- **A calendar day in a time zone.** Left out; "within N hours" covers the rules stated so far.
- **Cross invariants.** They stay ADR-0015's reservations (M0b).

## Consequences
- The schema gains `timers` (from M0b to now) and `reactions`. The check language gains `all`,
  `any`, three-argument `count`, `referrers`, `subset`, `same`, `hours_since` and `minutes_since`.
  `docs/domain-schema.md` says each, with an example.
- **TLC.** The TLA+ export leaves these out and names them, as it does for anything it cannot
  model (ADR-0043): what TLC checks is unchanged, and what it does not check is reported.
  Modeling them is later work.
- **The harness.**
  - It checks the timers' and reactions' declarations, and runs the checks that use the new
    functions like any other.
  - A virtual clock with scenario `advance` steps (ADR-0015) is not in this ADR. Firing timers is
    tested at the execution level.
- **The interview** does not ask about timers or reactions yet. An owner states them through the
  change loop, and an interview stage for them is later work.
- **M2's checks were frozen at an earlier revision.** These additions are not used by M2's frozen
  checks. If M2's declaration uses them, that is an amendment, reported with the run.

## Rejected
- **Lineage, metrics or schema contracts as framework constructs.** They name one domain's
  concepts. Every other domain would carry them unused.
- **Measuring inside the kernel** (the gate running SQL). It ties the kernel to one kind of system.
  Tools behind ports keep it general (ADR-0051).
- **Reactions as effects on other objects inside one command.** That would make one command change
  several aggregates atomically, which the store's per-stream append does not support (ADR-0015).
