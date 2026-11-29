# ADR-0062: When another system holds the record

- Link: ③ works as built (the gate stands in front of a system that already runs), ① iterate
  safely (what the gate claims stays true) · Status: **accepted**, 2026-11-29. The researcher asked
  for a new umbrella with the general capabilities a review of a real use found missing, in the
  order the review gave ("285 머지하고 새 umbrella 진행해"). The spec below was set by the assistant
  under that instruction. Drafted by the assistant.
- Extends: ADR-0015 (reservations), ADR-0028 (effects and replies), ADR-0052 (`toprope-proxy`),
  ADR-0059 (domain tools and timers).

## Context
In the common case, the gate is put in front of a system that already holds its records:
- The system has its own database and console.
- Its objects exist before Toprope sees them.
- People keep changing some of them without going through Toprope.

`toprope-proxy` (ADR-0052) already stands in front of such a system's MCP server. Before a gated
call, it reads the one object the call acts on (`load`). A review of a real use found four gaps.
None of them names that use's concepts, and each one a second, unrelated domain needs too
(ADR-0059 §1):

1. **Objects that exist only on the server, and changes made around the gate.**
   - Only the object a call names is read. The rest are unknown to the gate, so a rule over other
     objects (`referrers()`) does not see them.
   - When the server's stage differs from the gate's, the proxy logs it and goes on.
   - Nothing holds a call back, so the gate decides on a stage that is no longer true.
2. **A guard that reads other objects is not isolated.** "No active loan may name a removed book"
   is a precondition reading `referrers()`. A loan that starts while the book is being removed is
   not seen. Reservations (ADR-0015) were designed for this and left for M0b.
3. **A call whose answer never came.**
   - The proxy tells the agent "it may or may not have acted".
   - Nothing records that the effect's outcome is unknown, and nothing finds out later.
   - A second call can do the same thing twice.
4. **Periodic measurement.** A domain measures with its own tools on a schedule (ADR-0059 §1).
   `toprope-run tick` fires timers, but a proxy's upstream tools are reachable only from the proxy
   process, so no timer can call them.

## Decision

### 1. Sync: read the server's objects, and record what changed around the gate
- **The binding names list tools.** `sync: {<Object>: {list: <read tool>, id: <field>}}` gives,
  per object type, a read tool that lists that type's objects, and the field that holds each
  object's id. The tool's answer is a list of objects, or `{items: [...]}`.
- **`toprope-proxy --sync`** reads every listed object and writes a report:
  - **New objects** are recorded as the server's (a system fixture, `source` = the tool), as
    `load` does.
  - **Changed facts** (properties other than the stage) are recorded as read from the server
    (`<Object>ReadFromServer`), as `load` does.
  - **A different stage is drift.** The stage stays the gate's (ADR-0052 §4). A `DriftObserved`
    event records the gate's stage and the server's.
  - **Objects the server no longer lists** are reported as missing, and recorded as
    `MissingOnServer`. They are not removed.
- **When `load` sees a different stage**, it records `DriftObserved` too. Today it only logs it.
- **A gated call on an object with unresolved drift is refused** (`drift`). Its fix names the
  resolution.
- **A person resolves drift:** `toprope-proxy --resolve-drift <object> --keep gate|server`.
  - `server` takes the server's stage as the gate's (`DriftResolved`, with who decided).
  - `gate` keeps the gate's stage and records that the person decided.
  - An agent cannot resolve drift, as it cannot confirm a binding (ADR-0052 §7).
- **Periodic runs.** `--sync` runs once. A scheduler runs it as often as the domain needs.

### 2. Reservations: a guard over other objects, isolated
`reservations:` (ADR-0015) is implemented, with one addition, `blocks`:

```yaml
reservations:
  on-loan:
    on: Loan
    key: target.book          # the id the claim is on
    while_in: [active]        # a Loan holds a claim while it is active
    capacity: null            # any number of claims (default 1)
    blocks: [withdraw_book]   # actions on the keyed object refused while a claim is held
```

- **The reservation stream.** Each key is a stream of its own (`reservation:<id>:<key>`), and
  every command that claims, releases or blocks appends to it at the version it read. Two commands
  on the same key therefore cannot both succeed on a stale read: the store's per-stream append
  decides (ADR-0012).
- **Claims.**
  - A command moving an `on` object into a `while_in` state claims its key. It is refused
    (`reservation`) when the key is full or closed.
  - A command moving it out of `while_in` releases the claim.
  - A command changing the key while in `while_in` moves the claim.
- **Blocks.**
  - A `blocks` action on the object whose id is the key is refused (`reservation`) while any
    claim is held.
  - Otherwise it **closes** the key: no claim can be taken on it afterwards.
- **Order.** The reservation stream is written first, then the object's. If the object's append
  fails, the claim or the close is undone (`ReservationUndone`). A claim refused in that window
  is refused with `conflict`, which is safe to retry.
- **Invariants.** `scope: cross` with `enforced_by: <reservation>` is accepted. The gate enforces
  the invariant through the reservation. Its `check` is still checked by the harness and TLC (ADR-0060).
- **Out of scope.** Reservations in the TLA+ export. The joint model leaves them out and names
  them, and the explorer runs them on the interpreter.
- **Reading by type.** A store lists the streams of one object type: `EventStore.streams_of(type)`.
  `referrers()` and `scan` read only that type, not every stream.

### 3. Unknown outcomes: record them, and find out
- **An upstream call that raises** (no answer, a timeout, a dropped connection) resolves its
  effect as `EffectUnknown`, not as failed or pending. An unknown effect is never sent again by
  itself.
- **A gated call on an object with an unknown effect is refused** (`unknown`). It could do the
  same thing twice.
- **The binding names how to find out.** `read_back: {tool: <read tool>, done: <expression>}`
  on a gated tool. `done` is a check-language expression over `answer` (the read tool's answer)
  and `params` (the call's).
- **`toprope-proxy --resolve`** reads each unknown effect back:
  - `done` holds: the effect happened. Its reply action takes the read-back answer
    (`EffectSucceeded`, `read_back: true`).
  - `done` is false: it did not happen. The effect is failed (`EffectFailed`, `read_back: true`),
    so the same call can be sent again with a new key.
  - The read fails: the effect stays unknown.
- **A tool without `read_back`** keeps its unknown effects until a person resolves them:
  `--resolve-unknown <effect> --happened yes|no`.

### 4. Periodic measurement through the proxy
- **`toprope-proxy --tick-every SECONDS`** runs `Execution.tick()` in the proxy process, so a
  timer's action can `call: mcp:<tool>` an upstream tool. Its reply records what was measured as
  facts.
- **The other path** is a scheduler outside Toprope (cron, a workflow engine). It calls a gated
  tool or `toprope-run` with its own identity, and a declared action records the result.
- `docs/proxy.md` shows both paths. Toprope does not include a scheduler.

## Consequences
- **Example.** `examples/library/` has a catalog server (a small MCP server in the example) with
  books and loans. It shows each part:
  - a sync that finds a book withdrawn in the catalog's own console;
  - a loan and a withdrawal racing on one book;
  - a call whose answer is lost, then resolved by reading it back;
  - a timer that measures the catalog's freshness.
- **Schema.** `reservations` and `blocks` move from M0b to implemented. The binding schema gains
  `sync` and `read_back`.
- **Store.** Stores gain `streams_of(type)`, with an index each store maintains. SQLite and
  PostgreSQL add a table, created and filled from existing events when opened.
- **Unchanged.** A declaration without reservations, and a binding without `sync` or `read_back`,
  behave as before. One difference: a call whose answer never came is now `EffectUnknown`, and
  it blocks further calls on that object until resolved.

## Rejected
- **Making the server's stage win on sync.** The gate's stage is what its rules decided. A
  silent overwrite would make every rule's guarantee depend on who last used the console. Drift
  is shown and a person decides.
- **Guarding by re-reading at append time.** `referrers()` read again just before the append still
  races with a command on another stream. Only a shared stream (the reservation) puts the two in
  one order.
- **Retrying an unknown call automatically.** Without a read-back, a retry may do the thing
  twice. The proxy does not guess.
- **A scheduler inside Toprope.** Deployments already have schedulers. Toprope gives the tick
  and the actions, and leaves the schedule to them.
