# ADR-0074: When the system has no API

- Link: ③ works as built (the gate records only what the system really shows) · Status:
  **accepted**, 2026-12-23. Drafted by the assistant at the researcher's request ("어 adr부터
  만들어볼래?"), after a discussion of computer use against MCP. The researcher decided the four open
  points as recommended (at the end).
- Builds on: ADR-0052 (`toprope-proxy`), ADR-0059 (domain tools stay outside the framework), ADR-0062
  (sync, unknown outcomes, `read_back`), ADR-0069 §3 (observed facts), ADR-0073 (read visibility).
  Changes no link or hypothesis.
- Amends, for a `screen: true` binding only: ADR-0052 §3 (the call's answer is its result) and
  ADR-0062 §3 (a false `done` means it did not happen). §2 also repairs how every binding records a
  call.

## Context

The gate stands in front of a system through that system's tools (ADR-0052). Many systems a company
runs offer none: a marketplace's seller console, an ad platform whose API needs a review the company
has not passed, an in-house back office. An agent can still work there with computer use, by reading
the screen and clicking.

**Computer use cannot replace the gate's own surfaces.** An MCP call says "set the price of P-1 to
12000", so the gate can check it and a refusal can say how to fix it. A click at (412, 380) says
nothing a rule can read. An agent working in a person's signed-in browser is also that person, to the
system and to the gate, so `requires: human` holds nothing back.

**It can be the hands behind the gate.** `toprope-proxy` needs little for that, since its upstream is
any MCP server: one that drives a screen fits today. But the proxy takes an upstream's answer as the
truth, and a screen's answer is a guess. We ran three faults a screen makes against the proxy as it is
(the example shop, with a stand-in for the payments server):

| Fault | What the proxy does today | Result |
|---|---|---|
| The tool says it worked, and nothing changed | runs the reply action | the gate says `refunded`, the system says `paid` |
| The click went through, then the page closed and the tool answered an error | records `EffectFailed`, and tells the agent to try again with a new key | the retry refunded the order twice, because the system still showed it as `paid` |
| The run outlasts the proxy's 120-second wait, `--resolve` reads back before it lands | settles it as `did-not-happen` | the refund lands afterwards, and the gate says `paid`. Until it lands, the same call is allowed again |

`read_back` (ADR-0062 §3) is used only when no answer came. It would find the first fault. Alone it would
not stop the second: while the system still shows `paid`, a read-back says the refund did not happen.

**Reviewing this ADR found faults in the proxy as it is, for any upstream.** Each was reproduced:

| Fault today | Result |
|---|---|
| The proxy dies during a call | nothing marks it as unknown, and the same call with the same key is sent again |
| A timer calls a tool on an object with an unknown effect | it is sent: the hold is only in the agent's path |
| `read_back` on a server that sends numbers as text (`text_numbers`) | `done` compares `"5"` with 5, so the call is settled as not happened and may be repeated |
| The agent asks again while a call is held | the read records drift, which stays after the call is settled, so the object is held until a person acts |
| `did-not-happen` on an action that moved its object to an in-between stage | no failure reply runs, and the object stays there |
| The reply needs a field the read-back does not return | the reply is refused, yet the effect is recorded as succeeded |
| `read_back` on a tool that creates an object | the read is called with no argument name, and never settles |

## Decision

### 1. The agent asks for an action; an executor behind the gate works the screen
```
agent ──MCP──▶ toprope-proxy (rules, approvals) ──allowed action──▶ executor ──▶ the system's screen
                       ▲                                                              │
                       └──────────────── read back: what the screen shows now ◀───────┘
```
- **An executor is an upstream MCP server**, bound like any other. It offers one tool per action
  (`set_price(product, price)`) and read tools (`get_product`, `list_products`). It offers no
  general tool (`click`, `open_url`, `do(instruction)`): a binding could not say which action that is.
- **It gets the allowed action's typed inputs and nothing else**: no text the agent wrote as an
  instruction. Text on the page is data, never an instruction.
- **Toprope's core gains no browser and no model.** Executors live outside it, as domain tools do
  (ADR-0059). Toprope defines what one must answer, and an example shows one.
- **The screen comes last.** Use the system's API or MCP server if there is one, then its file import
  and export, then its screen.

### 2. One life for every call, whoever started it
These rules are for every `mcp:` effect, whether an agent, a timer, a reaction or an operation started
it. They live where effects are sent, not in the agent's tool. They apply to every binding.

1. **Look for an open call first.** If the object has one, the new call is refused before anything is
   read. A sync skips the stage of such an object. So a held call never becomes drift.
2. **Read** the object (`load`), and check for drift, as today.
3. **Record that it is being sent** (`EffectSent`), with what `load` read (`before`), before calling. An
   effect that was sent and has no outcome is unknown: it is held, `--resolve` sees it, and nothing sends
   it again.
4. **Settle it** as one of:
   - **happened:** the reply runs with `ok: true`. If the reply is refused, the effect stays unknown. The
     proxy does not start when a required param of the reply comes from no answer.
   - **did not happen:** the reply runs with `ok: false`, as for any failed call (ADR-0028), so a
     declaration can leave an in-between stage.
   - **unknown:** the object stays held.
5. **When a call is settled and the two stages agree**, any drift recorded for it is closed.
6. **A rule that reads other objects waits for them too** (added 2026-12-26). If a rule of the action
   reads another object with a call that is not settled, the new call is refused, as in 1. Otherwise a limit
   over several objects would not count that call. A call that was allowed and is not sent yet counts as
   well. Only what the decision reads counts, the values it sends included: an object it does not look at
   holds nobody. For `referrers()`, a call whose reply may create or link such an object counts, whichever
   object it is about. A reaction held behind a call of the same command is taken when that command ends.
   A call whose process stopped before it sent it is settled by `--resolve` as `did not happen`, which is
   known, and is not sent late. A call from before the store's first `EffectSent` is unknown instead: an
   older version may have sent it without a mark.

   Three limits are not covered, and a declaration should avoid them:
   - a total that a reaction adds up on another object: the open call is on the part, not on the total.
     Count the parts instead (`count(referrers('order'), r, r.state == 'refunded') < 3`);
   - a reservation that starts only with the reply: name the stage in between in its `while_in`;
   - a reply that itself calls upstream: its rules are not asked to wait.

A read-back's answer is converted to the declared types as `load`'s is (`text_numbers`). If a value `done`
reads is missing or of another type, the call stays unknown.

### 3. For a screen, only a read-back settles a call
A binding says its upstream is a screen:

```yaml
upstream: {command: [python, console_executor.py], screen: true}
tools:
  set_price:
    action: change_price
    target: product
    load: get_product             # required for a screen
    read_back:                    # required for a screen
      tool: get_product
      done: answer.price == params.price
      unchanged: [title]          # these must read as they did before the call
      settle_after: 2m            # how long the system may take to show a change
  get_product: {read: true}
```

**Before sending**, `done` is checked against `before`. If it already holds, a read-back could prove
nothing, so the call is not sent. The answer says the system already shows this.

**After sending**, whatever the executor answered:

| The read-back shows | Settled as |
|---|---|
| `done` holds, and every `unchanged` field is as before | happened |
| exactly `before`, in every field `done` or `unchanged` reads, the run has ended, and `settle_after` has passed since | did not happen |
| anything else | unknown: it is read again, and a person decides if that never settles it |

- **Only the state from before counts as "did not happen".** A false `done` alone does not: someone else
  may have changed the object after the call landed.
- **The executor can say it never submitted.** It answers `{"submitted": false, "reason": …}` as
  structured content, and the call is settled as `did-not-happen` at once. An error without that field, or
  with text only, is not a failure.
- **A run that gave no answer may still be running.** It can be settled as happened by a read-back, but
  not as `did-not-happen` until stage 2 (below) can say the run ended. Until then a person decides.
- **Who reads back.** The proxy reads once right after the answer. If that does not settle it, the agent is
  told the call is not confirmed yet and is held. It is read again on the next call for that object, on each
  `--tick-every`, and by `--resolve`.
- **A read-back opens the page anew**, never the form that was just filled, and checks that the page is
  the target's.

**What a screen binding may not do yet.** The proxy does not start when:

- **the action sets a fact itself** beside its call. The gate would record it before anything was read
  back. Only the reply may set it;
- **the tool creates an object.** There is nothing to read before, and a console usually chooses the id
  itself. This needs its own design.

**A change relative to a number others move cannot be confirmed** (add 5 to a stock that is also being
sold): the total proves neither outcome. Set an absolute value, or let `done` look for a new record that
carries the change, compared with `before` (`answer.last_adjustment != before.last_adjustment and
answer.last_adjustment_qty == params.add`). Likewise, `unchanged` is only for fields nobody else changes.

**Runs that outlast the wait (stage 2).**
- The proxy passes the effect id as the run's id, and the executor offers `run_status(run)`: `running`,
  `ended` or `unknown`. If it cannot say, a person decides.
- The proxy's store lock is held to decide and to record, not while the upstream works or reads. What was
  read is checked again under the lock. This closes the hung-upstream item left from #235.
- An executor runs one action at a time per account in the system. Its run records and that lock are
  kept on disk, since `--resolve` and a second proxy each start their own executor process.

### 4. The last check before submitting is the executor's
- Just before the step that submits, it reads the filled form and compares it with the inputs and the
  target. If they differ, it stops with `submitted: false`. This is the only guard against changing the
  wrong object: a read-back of the target cannot see it.
- It also stops with `submitted: false` on a page it does not know, a sign-in or two-factor prompt, or
  a CAPTCHA. It names what it met, and a person handles it. It never works around one.
- **A procedure first, a model later.** The first executor follows a written procedure. A model may
  later find the way to the form, but the comparison and the submit stay code, and the model is
  accepted on the same faults (Consequences).

### 5. The executor has its own sign-in, and the agent has none
- The executor signs in with an account of its own, with the least rights the system allows. Where a
  system gives a company only one account, the executor alone holds that sign-in. Toprope's log says
  who asked, because the system's own log cannot.
- It never runs in a person's browser session.
- **What Toprope cannot stop.** An agent that can also reach the console by itself goes around the
  gate. Sync shows a changed stage as drift, and other changed facts only as read from the server.
  An agent that controls a person's signed-in browser can approve in the shell as that person; this
  is the open question from #85, now for screens too. The docs say both plainly: do not give an agent
  that works behind the gate computer use on a machine where the console or the shell is signed in.

### 6. Evidence is kept beside the log
- The executor keeps a screenshot of the form before submitting and one of the page read back. The
  effect's event holds their paths and hashes, not the images.
- A screenshot shows everything on the page, so it is shown only to someone who may read the whole
  object (ADR-0073). Images have their own retention and do not go into git.

### 7. A person confirms that the system allows it
Some systems forbid automated use of their screens. The person who confirms the binding (ADR-0052 §7)
also records that they checked this system's terms, and where. `--confirm-binding` asks for it and writes
it in the record (`confirmed: {by, at, sha256, terms: <link or note>}`). Any change to the binding clears
the record, so it is asked again. A `screen: true` binding without it does not start. Toprope does not
judge the terms.

### 8. Where automation is not allowed, a person is the executor
The same action, rules and approvals apply. Once allowed, it appears in the shell as work to do, with
the exact values. A person does it in the console and marks it done, and a read-back settles it.

**The one exception to §3** is a system that gives nothing to read back. The person's word then settles
the call, as an event of its own (`EffectReportedByPerson`), so no rule or report takes it as confirmed.

## Consequences

- **Order.** Each stage is useful without the next:
  1. The proxy, in two parts:
     - **1a, every binding (§2):** the open call checked first, `EffectSent`, the same path for every
       caller, settling with its reply, drift closed, typed read-backs, and `read_back` with `new_id`.
     - **1b, screens (§3, §7):** `screen: true`, `before`, `unchanged`, `settle_after`,
       `submitted: false`, and the terms record.
     1a is built. Where it is more exact than §2, or differs:
     - The start check on a reply's required params uses the read tool's output schema. Without one,
       a missing param shows only when the reply is refused.
     - A person's decision ends the hold even when the reply is refused. When the server itself
       answered that the call worked, "it did not happen" is not accepted.
     - `EffectAnswered` keeps what a call turned out to be before its reply runs, so a stop in the reply
       cannot lose it.
     - A held reaction is taken again only if its `when` still holds, as a timer needs its state.
     - A late reply (someone moved the object meanwhile) is recorded and does not keep the call open,
       as before.
     - The read and the drift check come when the action is decided. A call that waits after that (an
       action's second call, or one a reply makes) is sent without another check: its own action has
       moved the object's stage by then, which would look like drift. `--resolve` sends it, and it
       holds the object until then, so nothing overtakes it.
     - `before` is recorded from 1b on.

     1b is built. Where it is more exact than §3, or differs:
     - `before` holds only the fields `done` and `unchanged` read, as `load` read them. For a screen, a
       call with no such reading (an action's second call, one that waited) is read anew just before it
       is sent. Other bindings get no extra read.
     - A call that is not sent because the system already shows the change is settled as
       `did-not-happen`, with that reason. So is one whose `done` cannot be decided before the call,
       or whose page lacks an `unchanged` field.
     - What may not be recorded early is checked for every action that calls the screen, not only the
       one its tool is bound to. A stage counts as a fact the action sets: the action may move the object
       only to a stage a reply moves on. A handoff may not leave with the action either, and a reply
       that records something must have a precondition that fails when `params.ok` is false. A
       reply only the kernel takes may set facts beside its next call: its own is confirmed.
     - If the object cannot be read just before a call, the call waits and is tried again. A
       call that waited, for this or for an earlier one, is not sent once the object has changed stage.
     - An upstream call set off while a reply is applied is sent after it, at the reaction depth it was
       made at (ADR-0059).
     - The proxy refuses a page whose `id` is another object's. A page that names no object is the
       executor's to check, as §3 says.
     - `settle_after` counts to when the read-back was asked for, since its page may be that old.
     - A page that lacks a field it showed before the call (a sign-in page, say) never means
       `did-not-happen`.
     - `settle_after` may be left out. A call is then never settled as `did-not-happen` by a read-back.
     - Repeated looks do not retry a refused reply; `--resolve` does.
  2. Runs that outlast the wait (§3), in two parts:
     - **2a:** the run's id and `run_status`.
     - **2b:** the store lock is not held while the upstream works. Decided 2026-12-26, when a lock simply
       let go was shown to send one change twice:
       - An object has a lock of its own, held until its call ends. The system frees it when the process
         dies, so a call still going is told from one whose process stopped.
       - Calls still go one at a time, unless the binding says `parallel: true`: only who binds a server
         knows that it takes several at once, and a screen's executor does not.
       - §2's rule 6 comes first, since a call that is still going is not counted either.

     2b is built. Where it is more exact:
     - There are three locks, taken in this order: the calls' (one at a time, or shared with
       `parallel: true`), the objects', and the store's, which is held to decide and to record. A small
       model of every order of three calls, a `--resolve` and up to two crashes, and a run of real
       processes killed at random, found no change sent twice and no limit broken.
     - Every action that goes through the gate holds its object, one that calls nothing upstream too: an
       object may not move to another stage while its call is in the server. One that calls nothing lets it
       go once it is recorded, so that calls that book on one shared object do not wait for each other.
     - A call never waits for an object while it holds one. A reaction that meets one in use is held, and
       tried again when its command has ended; if the object stays in use, the next tick or `--resolve` takes
       it. A timer's action is taken by the next tick.
     - What was read before the store was let go is read again before it is decided on.
     - A call waits 30 seconds for others. Then it says that they still run, and the same key can be
       asked again.
     - `--resolve` passes over an object in use. `--resolve-unknown` and `--resolve-drift` wait for it.
       `--sync` goes alone, since a list read during a call may be older than the call.
     - A page is read again if the gate's record of the object changed while it was read.
     - Reads that pass through (`read: true`) take no lock.

     2a is built. Where it is more exact than §3:
     - The binding names the tool (`upstream.run_status`). Each acting tool takes the id as `run`, which
       the proxy fills in and does not offer to the agent. The proxy does not start if one lacks it.
     - The status is asked before the page is read, so a page is never older than the `ended` it is
       judged with. `settle_after` counts from when `ended` was first heard, which is recorded.
     - `ended` with `submitted: false` settles the call at once, as the lost answer would have.
     - While the executor says `running`, nothing is settled, even if the page shows the change: the run
       may do more, and would undo a later call. A read-back alone can still settle as happened a run
       nobody can speak for.
     - The id is the effect's id and a random part, kept with the call: two stores in front of one
       executor may hold an effect of the same id.
     - With `run_status`, an answer that is an error does not mean the run ended, so the proxy asks.
     - Anything else the tool answers counts as `unknown`. When it does not answer, or answers with an
       error, nothing is settled: it may be busy with that run. It is asked again at the next look.
     **As built (after stage 2, for a server that is no screen):**
     - The proxy reads a call back by itself: when its answer is lost, when something is asked of its object
       or of an object whose rule reads it, and at each tick. Before, only `--resolve` did.
     - By itself it settles "it happened" when `done` holds and did not hold before the call. "It did not
       happen" needs `settle_after`, which such a binding may now name too: the object is as it was before,
       that long after the answer was lost. Without it the call stays unknown, as it did.
     - How the object was is known only when it was read for this call. It is not for a tool that creates an object
       or has no `load` of the read-back's tool (`settle_after` is refused there), nor for an action's second call
       or one whose reaction called upstream first. A person decides those, unless `done` shows it to `--resolve`.
     - A read that no longer shows a field it showed before settles nothing: it may be an error sent as data.
       If the call itself removes such a field, `--resolve` settles it.
     - Each of these reads waits 10 seconds at most. Within one call none follows a read that got no answer in time.
     - Whoever settled it: when a read-back found that a caller's last call on an object worked and the caller was not
       told, asking for the same change under a new key says so once, and sends nothing. Asked again, it is a
       new change. For a screen too.
     - Reactions held behind the call are tried once a look has settled it, for a screen too. One whose object is in
       use then waits for a tick or `--resolve`, as in stage 2b.
     - `--resolve` waits for `settle_after` too where it is named. Where it is not, it settles a false `done`
       as "did not happen" at once, as before.
     - A `settle_after` of 10 seconds or less is waited out in the call itself, with the store let go and the
       object held, so the agent gets a definite answer. It is not waited out for a longer one.
     - A call whose proxy died has no time at which its answer was lost. It counts from when it was sent, plus
       the 120 seconds a proxy waits for an answer. Times are the machine's clock: set forward, it settles early.
  3. An example executor (Playwright, a written procedure) in front of a stand-in console, and
     evidence.
  4. A person as the executor, in the shell.
- **How it is judged.** The gate must never record what the system does not show, and never do the same
  thing twice.
  - 1a: the seven faults in Context's second table, each a test that fails today.
  - 1b: a success that changed nothing, one that was already so, an error after the submit, a console that
    shows the change late, someone else's change in between, and a run that lands after the wait (it stays
    held).
  - 3: also the wrong row, a number read wrongly, a changed layout and a sign-in prompt.
- **More calls stay unknown.** When the screen proves nothing, a person decides. That is the price of not
  guessing.
- **Slower.** A screen call adds a read before and a read after. It suits a few consequential changes,
  not bulk edits.
- **A misread can still pass** if the executor reads the screen wrongly in the same way twice. Reading
  the page's elements rather than its picture, where possible, makes this less likely.
- **Other bindings.** Without `screen: true`, an upstream's answer is still its result, and a false
  `done` still means it did not happen. What changes for them is §2's repairs. A call that lands after
  `--resolve` read it back can therefore still be settled wrongly there, unless the binding names
  `settle_after`. `run_status` is for a screen.

## Rejected

- **The agent uses the screen, and Toprope watches.** A rule would have to guess the action from
  clicks, and would see it only after it happened.
- **Computer use inside Toprope's core.** It ties the kernel to a browser and to a model, for
  something each system does differently.
- **Trusting an executor that checks itself.** The one that made the mistake would report on it. The
  gate asks for the read-back itself.
- **Treating every upstream like a screen.** An API's answer is normally the truth, and the extra
  reads would slow every existing binding.
- **Retrying a failed screen call automatically.** ADR-0062 §3 already says why: it may do the thing
  twice.

## Decided on the open points (2026-12-23)

The researcher took the recommendation on each ("추천대로 하고 PR 열어줘").

1. **When to build.** Stage 1 now, since it only strengthens the proxy. The review of this ADR (#384) then
   split it: 1a repairs the proxy for every binding, 1b adds screens. Stages 2–4 when a real domain has
   a system without an API. On the same day, after `v0.4.0`, the researcher started stage 2 ahead of
   such a domain ("2단계 시작하자"); stages 3 and 4 still wait for one.
2. **A model in the executor.** Not in the first one (§4).
3. **A person as the executor (§8).** Kept in this ADR, built last. Without it, a system that forbids
   automation stays outside the gate.
4. **The terms record (§7).** Required, not a warning.
