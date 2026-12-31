# toprope-harness

Link: ① ② ③ ④. The generated harness of ADR-0010, at the model, Execution and MCP levels
(M0a). A2UI view checks come in M0b.

```bash
uv run toprope-harness --domain my.domain.yaml                      # all levels
uv run toprope-harness --domain my.domain.yaml --levels model --examples 500 --json report.json
uv run toprope-harness --domain my.domain.yaml --levels model,shell   # a person's form posts (docs/shell.md)
```

It exits 1 on any finding. From Python: `toprope.harness.run_harness(domain)` returns a
`Report` (`ok`, `findings`, `coverage`, `minimal_flows`, `summary()`, `to_json()`).

## The regeneration check (ADR-0028)
```bash
uv run toprope-harness --composition self.composition.yaml --regen-check
```
1. It serves every member from its declaration and runs the harness at every level.
2. It regenerates everything from the files and runs again.
3. The two runs must agree, and both must pass.
4. Each action that calls a kernel service is taken once, end to end, with a recording
   kernel. Its calls must be resolved and its replies accepted.

## What it runs

| Part | What it checks |
|---|---|
| **Small world** | Grown from the fixtures by applying allowed transitions (bounded BFS). One person per role, named after `world.actors`. Matrix states never reached are reported as `unreachable`. Every example is explored; a grown instance in a state already seen is explored too when it lets a role take an action no instance there did, so an example the next step refuses does not hide the stages after it. A state the declared moves reach but the small world does not is an `untested` warning with its cell count, and the summary's first line says so after `PASS`. The world grows with the default params and with params read off each target: for a precondition that compares a param with what the target holds (`params.v == target.v`, `params.amount <= target.limit`), the value it holds and, for a number, one step either side; all equalities at once. Growth explores at most 500 instances. |
| **Cell tests** | Every (state, action, role) cell, from a world instance in that state. Expected outcomes come from the declared matrix, actor rules and preconditions, read directly rather than through the interpreter's decision, so these tests also check the oracle against the declaration. |
| **Param tests** | Each allowed cell, on every instance in its state, with one param of a finite type (boolean, enum, integer) set to each other candidate value. Expected outcomes come from the declaration; an invariant guard is a finding. A cell test takes the default params only, so a move that breaks an invariant only with another value (a kernel reply with `false`) went unseen until TLC found two (ADR-0043). |
| **Precondition tests** | For each precondition: an instance on which it is the first to fail (a boundary instance, such as `E-bare`). When no world instance is one, it is made from one by setting a single property or param the precondition reads to another value of its type, or to an actor's id, keeping every invariant. |
| **Boundary tests** | At a precondition that compares one target property or param with a number (`target.days <= 7`), the value that just passes and the one that just fails (7 and 8), from an instance where the cell admits the action and every other precondition holds (ADR-0061 §1). A comparison of two paths or of an expression has no single threshold and gets none. |
| **Stale reads** | For each observed property (ADR-0069 §3) an action's preconditions read: the first instance it would take with that property never recorded, and read one minute after `fresh_for` ends, both refused `stale`; and, on an instance where every check passes, read one minute before it ends, with the cell's outcome. A level that counts the age another way (whole hours, another clock) fails at the bound. How long a fact is trusted is a choice no case can judge: the change check's `capability` warns when it grows. |
| **Create tests** | Every create action, for every role. |
| **Invariant checks** | After every step at every level. An `invariant-guard` outcome is reported as an invariant finding: the declaration allows a transition its invariants forbid. |
| **Contradictions** | A move its preconditions allow and an invariant refuses (`invariant-guard`) is safe, since the gate refuses it, but the declaration then says yes and no to the same step: the caller reads the invariant's sentence, not the rule, and a change a rule should allow goes to a person. From every small-world instance, each action is taken with the params at a limit (read off the target, and carried from another action's check into the action that sets what it reads), then up to two more moves follow; a state already reached is not searched again, and the search stops after 4000 commands. Each (action, invariant) met this way is a `contradiction` finding with the path that reached it, told in words. `contradictions=False` turns it off. (`harness/contradict.py`) |
| **Parity** | Each outcome, each allowed-actions list and each stored event stream must equal the model level's. |
| **Replay parity** | Folding an object's stored events rebuilds exactly the state the command produced. |
| **Race tests** | Two actors on one cell at once, through Execution on a durable store. The pair of outcomes must be the outcome of one of the two serial orders, and the invariants must hold (`docs/semantics.md` §3). |
| **Bounded exploration** | Action sequences on the model level, bounded by depth and a fixed number of derandomized examples (Hypothesis `find`), never by wall-clock time. A violation is shrunk to a **minimal flow** in domain terms (who did what, from which state). A declaration with operations or cross invariants is explored jointly and breadth-first instead (ADR-0060 §3). Where that finds nothing, a **wider search** goes breadth-first on the model with the values TLC tries for each param, every actor and one object from each creating action, to 5 moves (`depth`) or 4,000 commands. The report's `exploration.wider` says how far it went, and `complete` only where nothing was left out. The change check runs the first search alone. |
| **Flows** | The declaration's `scenarios`, run as written at every level. A step by `{external: kernel}` states a kernel service's result. |
| **Who can end it** | For each state that is not final, not the initial one, and not left by a timer: whether people's moves can take an object out of it (moves that keep it in place, such as an agreement recorded, are followed but are no way out), and whether it needs several roles of which none can end it alone (`waits-on`: any one of them can hold it there by not acting). "No way out" is a `stuck` warning, judged as `stuck` is (a state a non-person move may leave, a refusal reading another object, or one left through approvals is not judged). |
| **Coverage** | Decided cells covered per level, undecided cells, cells with no instance (gaps), precondition boundaries, boundary tests, invariants exercised, flows passed, race tests, unreachable states. |
| **Stuck states** | A warning for each state of the small world that is not final (some cell of its row is not `deny` or `n/a`) where every person's every action is refused, as the gate words it. It is not judged where `system`, a kernel service or a handoff may still act on the type, or where the refusing check reads another object, which may move. A refusal by an `undecided` cell is named as a way out. A warning, since an object may be meant to stay there (an order past its refund window). |

Each case runs on its own clone of a world instance (`<id>~h<n>`), so cases never
interfere. Setup loads clones as fixtures and is not under test. Every action and read under
test goes through the level's own surface, which for MCP means the generated tools.
A declaration runs each case in a world of its own instead, with the case's object in the place of its example, where a clone would count
twice or use up another case's claim: a check asks for another object's `referrers()` or leads back to its own type
(`target.store.products`), or a reservation has a `capacity`. Each capacity up to 20 is tried with one place left and with none, copies of the object holding the others; one no
case comes to is a warning.

A finding (a failing cell test, an invariant violation, a parity, replay or race failure, a
failing flow, or an exploration counterexample) fails the run. Coverage gaps are reported
and do not fail it: they are the interview's next questions (ADR-0010 §2).

## Limits in M0a
- Cell tests use one person per role. Agents (principal and grant) are covered by the
  Execution and MCP tests, but are not yet in the generated cells.
- Cell tests give each required param one default value (the first enum value, the first fixture
  of a `ref`, or a type default). Param tests set one finite param (boolean, enum, integer) to each
  other value; a precondition test may set one param to another value. Strings and `ref`s keep
  their default.
- The small world grows one instance per (object, state), so a break that first needs a state it
  never builds is TLC's to find ("What each one catches", above).
- Clones carry their outgoing links. No other object links to a clone.
- Exploration runs on the model level. A minimal flow it finds can be replayed on the other
  levels like any other flow.
- Results are not cached yet. Incremental selection and the result cache come with
  sub-PR 9 (ADR-0013).

## Mutants: can the harness fail?
```bash
uv run toprope-harness --domain my.domain.yaml --mutants
```
A check never seen failing proves nothing. `--mutants` runs the harness once per seeded break,
given to the execution level only, while the model level and every expectation read the real
declaration. So each mutant stands for an implementation that drifted from the declaration:
- a skipped precondition;
- a role that may no longer act;
- a skipped `set` effect;
- a cell refused, retargeted to another state, or allowed where it was denied;
- a `sum()` that leaves out one object.

Each must be caught by some finding. A survivor is a break the harness cannot see, and the
command exits 1. Either a case is missing, or the mutant behaves like the declaration in every
state the harness can build (for example, a precondition that always holds).
`toprope.harness.mutants.run_mutants(domain)` returns the same report.

Where a precondition limits a `sum()` (ADR-0077), the harness tries a number param at the last value the limit allows and at the
next one. If the examples have no such pair, a `limit` warning says that the limit was never tried. The mutant `short-sum` leaves
one example out of the sum, then another (8 at most), until a case notices; one that survives means that no example near the limit has
another object that adds something.
Both look at preconditions, not at a policy's `check` rules.

## Cross-check with TLC (ADR-0043)
```bash
uv run toprope-harness --domain my.domain.yaml --tla DIR    # the model level as TLA+, for TLC
python tools/tla_check.py --jar tla2tools.jar DECLARATION... # what the `tla` CI job runs
```
Exploration samples action sequences. TLC enumerates every reachable state of the exported model
and reports the shortest path to each broken invariant. Each path is replayed on the model level
from the same fixtures (`toprope.tla.replay`):
- **known**: reproduced, and the harness reports the same invariant broken. The harness fails on
  it already.
- **harness gap**: reproduced, and the harness missed it. Exploration did not reach the break.
- **model mismatch**: not reproduced. The export and the interpreter disagree on what the
  declaration says.

The `tla` job fails on a harness gap, a model mismatch, a model TLC cannot check, or a reached
state bound. A world the model cannot hold (a non-integer number in a fixture) is `not checked`,
with the exporter's gap as a signal, and does not pass; `--tla DIR` stops with the same error. It also requires a seeded break (`tests/tla/`) to be found and reproduced, so a
silent pass cannot mean that TLC checks nothing: one break in a step on an existing object
(paid-media without a precondition), one made by creation alone (Delivery creating a request
already deployed), and one read through a link (Authoring creating an Element that cites no
Source). Actions that read through a link a field some action changes are left out
of this model (not of the joint one, below) and listed with every run. A fourth seeded break goes through time (an experiment
approved 60 days after its draft, against a 30-day rule).

Time is the harness's clock, frozen, as in replay: `now()` is that instant, an effect stores it
as its ISO string, and every ISO time the model can hold (fixtures, the datetime candidates, the
clock) has its offset and its whole days in two tables, for comparisons and `days_since`.

A link path reads the linked objects from their fixtures, a constant (`Fix_<Object>`). It is
sound only for what no modeled action changes, so that is all a path may read, over one link or
several: whether the linked object exists, and fields and links no action sets. Then the instances stay independent.

Creating actions are modeled: each created type gets one fresh id (`new-<Object>`), the empty
world is one more start, and a creating step runs only from it, so a run follows one created
object as it follows one fixture. A creating param that no expression reads gets one value. A
receiving domain's actions for `system` (what a handoff acts as) run as that actor.

TLC's model starts from one fixture at a time, or from the empty world. No modeled step or invariant reads another instance
(a link reads a constant, and a `ref` param is only an id), so the instances are independent, and
checking each alone reaches the same states in a sum instead of a product.

### The joint model (ADR-0060 §3)

A declaration with operations or cross invariants is exported **jointly**:
- One state holds every fixture, and a link reads the live object, over several links too. `referrers()` of the target
  or of another object is modeled.
- TLC stops after 10 minutes on one declaration, which is then `not checked`: an action that takes four or more optional params
  something reads can have millions of moves. Where the whole declaration takes more than 5 of them, or reaches the state bound, each
  invariant is checked alone in the other 5 (below).
- A list param is tried with each value alone, all of them, and none.
- An optional param is tried left out and given. Where nothing the model reads asks for it, only left out.
- A `ref` param takes the ids of recorded objects of its type, not one that names nothing, which the gate would take. It also takes the object of its type the model can make, once it is made.
- A reservation whose key goes over two links, or reads a linked object's field that changes, makes the declaration
  `not checked`: a claim stays on the key it was made with, which this model does not hold.
- `runs` holds each operation's run. `lag` is there when a cross invariant has `within`.
- Each action's gate is `Can_<action>_<role>(i, params)`, and its effect is
  `Do_<action>_<role>`. A step takes `Do_`. An operation's step uses both, so the gate an
  operation meets is the one a command meets.
- `system` takes no step on its own.
- Approvals (ADR-0066 §2), in an independent model too: `appr` holds who approved which action, on which object and with which params, and
  the roles it counted for. The call that completes them takes the step; any other is a move that only adds to it (`last` ends with
  `"pending"`). Any step on the object drops its approvals. Only one call waits per object at a time, since completing one drops the
  others. Where an action needs several people of one role, the model has as many, and so has the harness's wider search. It has one
  more for each check on the action that reads the actor's id, and everyone the world names, so that somebody is left where, say, the
  author may not approve. An action whose approvals no reachable state completes is `checked, but never took`, which does not pass.
  `within` is not modeled: it only takes approvals away.
- A cross invariant is `Settled => ...`, and `within` uses the `lag` counter.
- `referrers()` and the quantifiers are modeled here. In an independent model they are still left
  out.
- Reactions and timers (ADR-0061 §2): `pending` holds the queued reactions and `fired` the timers
  fired for an object's current entry into their state. Every step adds what it triggers
  (`Trig`) and re-arms timers (`Rearm`). `Deliver_<reaction>` and `Fire_<timer>` take the action
  through the same gate. An action on an object with no matrix is modeled here too.

An operation's moves name themselves in `last` (`<<"op", name, "start" | "step" | "resume", ...>>`).
The replay takes them with the explorer's own moves, so TLC's trace and the explorer's flow are
compared move by move. `examples/two-stores`, `tests/tla/two-stores.within-1` and the `tests/joint/late-view*` variants are
seeded breaks in the `tla` job. TLC and the explorer both find each as a shortest flow, and the replay judges it
reproduced.

### One invariant at a time
A number an effect adds to has no end, and fields that have nothing to do with each other multiply the states. An invariant depends on
a part of the declaration: what writes the fields it reads, what guards those writes, what the guards read, and so on (`tla/cut.py`).
Where the whole is too large, or grows a number past the 32 bits TLC holds, TLC checks each invariant on its part, with the same answer:
- a break is replayed on the whole declaration;
- an element no invariant depends on is not followed, and the report names it (`by_invariant`). Whether any state allows it is
  then not known, where a check of the whole would say `never took`;
- each part has an equal share of the time that is left; an invariant whose own part is too large is named, with why, and the
  declaration is `not checked`;
- an invariant with `within` counts moves, so nothing is cut for it.

### What each one catches
The harness builds a small world: from the fixtures, one grown instance per (object, state). Its
cell and param tests take **one step** from those instances, and exploration samples short
sequences from them. TLC follows **every** reachable state.

| | Harness | TLC |
|---|---|---|
| Finds | a break one step away from an instance the small world holds, with any finite param value | also a break that first needs a state the small world never builds |
| Runs | in the change check, on every commit, before approval (seconds) | in the `tla` CI job, on every pull request; and in the change check where a TLC jar is configured, which an approval there requires (ADR-0044) (minutes) |

Two breaks TLC found in the self domains (#139, fixed in #140) show the line:

- **One step, now the harness's.** In Authoring, the fixture commit `C1` is already approved, and
  a kernel reply `record_check` with `passed: false` breaks
  `approved-commits-passed-their-checks`. The start is in the small world, and the break is one
  step away. A cell test takes the default params (`passed: true`) and missed it; param tests
  take `false` too.
- **Two steps, TLC's.** In Delivery, the fixture `R4` is deployed (`done`). `preview` takes it
  to `previewing`, still deployed, and then `record_build` with `harness_ok: false` breaks
  `deployed-builds-passed-their-harness`. The small world holds one `previewing` instance,
  reached from a request that was never deployed. So the harness never starts from "previewing
  and deployed", while TLC does.

So a break of the second kind is not caught by the harness. Where a TLC jar is configured
(`TOPROPE_TLC_JAR`), the change check runs TLC too, and the kernel approves only a commit whose
`tla` check passed (ADR-0044). The human-request workflow, where approvals from a cloud session
run, has one. Without a jar, the `tla` job on the pull request that carries the change catches it. Closing that gap would mean several
instances per state in the small world, at the cost of the harness's speed.

## The mechanical layer (ADR-0035)
Besides the examples, the harness generates objects from the declaration's types, enums and
links, in every stage, keeping only those that satisfy every invariant, and runs every
(stage, action, role) cell on them at every level. It needs no examples.
- **Parity** across levels on generated objects: a failure.
- **Not inductive**: from an object every invariant allows, a move the matrix allows breaks
  an invariant. Reported as a **warning** (`kind: inductive`, in `Report.warnings`): the
  start may be one no real history reaches, but nothing in the declaration rules it out.
  Strengthen an invariant (rule out the start) or a precondition (refuse the move).
- **Unreachable from creation**: stages no declared move reaches from the stage a created
  object starts in (a static walk of the matrix), reported apart from "unreachable from the
  examples".

Generation is seeded (3 objects per cell), so runs are reproducible and cached per action
by the incremental check (ADR-0013). The change check reports non-inductive invariants as
`harness` warnings and unreachable-from-creation stages as `semantic` warnings.

## Attaching an implementation (ADR-0060 §5)

An implementation you already have can be a harness level. Nothing is generated from the
declaration. The harness checks your code against it.

```text
toprope-harness --domain examples/refunds/refunds.domain.yaml --surface examples/refunds/impl.py:surface
```

`--surface MODULE:FACTORY` adds the level `impl`, built by `FACTORY(domain, clock)`. The levels
default to `model,impl`. The factory returns a `Surface` (`toprope.harness.surfaces`): `seed`,
`do`, `state`, `allowed`, `lookup`, and optionally `events`. For a pure core, wrap it in
`toprope.harness.attach.PureSurface(domain, clock, decide=..., evolve=...)`:

- `decide(command, state)` returns a list of events, or `Refused(code, reason)`. `command` is
  `{"action", "target", "params", "actor": {"id", "kind", "roles"}}`. `state` is the target's
  state, with its `id`, or None.
- `evolve(state, event)` returns the next state.
- `allowed(actor, type, state)` (optional) returns the actions the actor may take. Without it, the
  harness does not compare allowed actions on this level.

A refusal names Toprope's code for it, so a cell test can tell why. The codes:

| Code | When |
|---|---|
| `actor` | the actor's roles may not take the action |
| `matrix`, `not-applicable` | the matrix refuses it in this state, or it does not apply here |
| a precondition's id, a rule's id | that precondition or outcome rule is not met |
| `invariant-guard` | the change would break an invariant |
| `not-found`, `exists`, `invalid-command`, `unknown-action` (status `rejected`) | the command itself is wrong |

On an attached level the harness runs the cell, precondition and create tests, the invariant
checks after every step, the example flows, the mechanical layer, and parity with the model.
Parity compares what an implementation can be asked to match: the status, the code, and on
success the object's state. A reason is in your own words, and your events have your own shape.
See `examples/refunds/impl.py`.

**Mutants of an attached level.** `--mutants` with `--surface` cannot edit your code. Each mutant
wraps your surface with one break instead, and the harness must kill each one:
- `refuse:<action>`: an admitted command is refused;
- `admit:<action>`: a refused command is reported done;
- `wrong-state:<action>.<state>`: the object is left in another state;
- `drop-effect:<action>.<field>`: a field the action sets is not set.

## In CI (ADR-0060 §6)

```text
toprope-harness --domain d.domain.yaml [--surface impl.py:surface] --ci --json report.json [--tlc tla2tools.jar]
```

One run gives one report, needing no network and no LLM. It holds:
- `toprope.version` and the declaration's name and version;
- `cells`: decided, covered per level, undecided, and without an instance;
- `exploration`: its mode, its bounds (examples and depth, or the joint model's depth and
  states) and its counterexample;
- `findings` and the full `harness` report;
- `mutants`: each one `killed` (with the kinds of finding that killed it) or `survived`;
- with `--tlc`, `tlc`: TLC's verdict, its distinct states, what the model leaves out, and the
  replay's verdict on a counterexample.

The exit status is 1 on any finding, a surviving mutant, or a TLC verdict that does not pass.

Install a pinned Toprope, from a commit or a tag:
`pip install "toprope @ git+https://github.com/SteamShon/toprope@<sha or tag>"`. Or build a wheel
with `uv build` and install that. Fetch TLC with `tools/fetch_tlc.sh OUT.jar`. It reads
`TLC_VERSION` and `TLC_SHA256`, takes the pinned jar from this repository's release, and accepts
only that hash.

## Handoffs explored across a composition (ADR-0061 §3)

```text
toprope-harness --composition examples/shop-shipping/shop-shipping.composition.yaml --explore-handoffs
```

After each member's own harness, the members are explored **together**, breadth-first:
- **The state** holds every member's joint state (objects, runs, queued reactions) and the
  handoffs written and not yet delivered.
- **Members' moves** are each member's own: actions, operations, reactions, timers.
- **A handoff** that a member's command writes to the outbox is queued, if the composition wires
  it. Delivering it is a move of its own: the receiver's command, as `system` with id
  `handoff:<sender>.<handoff>`, keyed by the handoff's id. Any queued handoff may go next, so one
  can arrive late, and two in either order. A second delivery of the same one is not a move: its
  key returns the stored outcome.

**The findings**, each with a shortest flow and told in domain words:
- a member's invariant broken;
- `handoff-refused`: the receiver refused a handoff whose sender's command was admitted, so work
  was asked for and not done.

In `shop-shipping`, the shop places an order and then cancels it, and the cancel's handoff
reaches shipping before the request it cancels. The exit status is 1 on a finding.

It is opt-in, because a composition's states are the product of its members'. The report's
`(handoffs)` entry gives the depth, the states and whether the bound was reached. TLC does not
model compositions yet.

A domain where an action names `system` (an operation's worker, a timer, a reaction, a handoff's
receiver) has the `system` actor in its harness world. So the cells `system` takes are tested at
every level.

