# ADR-0074: When the system has no API

- Link: ③ works as built (the gate records only what the system really shows) · Status:
  **accepted**, 2026-12-23. Drafted by the assistant at the researcher's request ("어 adr부터
  만들어볼래?"), after a discussion of computer use against MCP. The researcher decided the four open
  points as recommended (at the end).
- Builds on: ADR-0052 (`toprope-proxy`), ADR-0059 (domain tools stay outside the framework), ADR-0062
  (sync, unknown outcomes, `read_back`), ADR-0069 §3 (observed facts), ADR-0073 (read visibility).
  Changes no link or hypothesis.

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

`read_back` (ADR-0062 §3) would find the first two, but it is used only when no answer came.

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

### 2. For a screen, only a read-back settles a call
A binding says its upstream is a screen. Every gated tool must then have a `read_back`, or the proxy
does not start:

```yaml
upstream: {command: [python, console_executor.py], screen: true}
tools:
  set_price:
    action: change_price
    target: product
    load: get_product
    read_back:
      tool: get_product
      done: answer.price == params.price
      unchanged: [title, stock]     # new: these must read as they did before the call
      settle_after: 2m              # new: how long the system may take to show a change
  get_product: {read: true}
```

- **The reply action runs only when `done` holds**, whatever the executor answered.
- **The executor says whether it submitted.** An error with `submitted: false` is a failure and safe
  to repeat. Any other error is unknown (`EffectUnknown`), so calls on that object are held.
- **`done` can compare with the state before the call** (`before`, what `load` read), so a relative
  change can be checked: `answer.stock == before.stock + params.add`.
- **`done` is false:** the effect stays unknown until `settle_after` has passed since the run ended.
  Only then is it `did-not-happen`.
- **`done` holds but an `unchanged` field moved:** something else changed too. The effect stays
  unknown and a person decides.
- **A read-back opens the page anew** and checks that the page is the target's. It never reads the
  form that was just filled.

### 3. A run that outlasts the wait is still running
- The proxy passes the effect id as the run's id, and the executor offers `run_status(run)`:
  `running`, `ended` or `unknown`.
- `--resolve` settles nothing as `did-not-happen` unless the run has `ended`. If the executor cannot
  say (it restarted), a person decides.
- The proxy's store lock covers the decision and the record, not the run. While a run is open, its
  object is held and other objects are not. This also closes the hung-upstream item left from #235.
- An executor runs one action at a time per account in the system.

### 4. The last check before submitting is the executor's
- Just before the step that submits, it reads the filled form and compares it with the inputs and the
  target. If they differ, it stops with `submitted: false`.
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
also records that they checked this system's terms, and where. Without that record a `screen: true`
binding does not start. Toprope does not judge the terms.

### 8. Where automation is not allowed, a person is the executor
The same action, rules and approvals apply. Once allowed, it appears in the shell as work to do, with
the exact values. A person does it in the console and marks it done. A read-back settles it if one is
possible. Otherwise the event says a person reported it, and that nothing confirmed it.

## Consequences

- **Order.** Each stage is useful without the next:
  1. The proxy: `screen: true`, settling by read-back, `submitted: false`, `before`, `unchanged`,
     `settle_after`, the terms record. Any upstream may use the new `read_back` fields.
  2. Runs that outlast the wait: `run_status`, and the lock held only for the decision.
  3. An example executor (Playwright, a written procedure) in front of a stand-in console, and
     evidence.
  4. A person as the executor, in the shell.
- **How it is judged.** The stand-in console makes these faults on purpose: a success that changed
  nothing, an error after the submit, a run that lands late, the wrong row, a number read wrongly, a
  changed layout, a sign-in prompt. In each, the gate must never record what the console does not
  show, and never do the same thing twice. The three in Context fail today, so their tests fail
  before stage 1 and 2.
- **Slower.** A screen call adds a read before and a read after. It suits a few consequential changes,
  not bulk edits.
- **A misread can still pass** if the executor reads the screen wrongly in the same way twice. Reading
  the page's elements rather than its picture, where possible, makes this less likely.
- **Unchanged.** A binding without `screen: true` behaves as before, and its `read_back` keeps its
  meaning.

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

1. **When to build.** Stage 1 now, since it only strengthens the proxy. Stages 2–4 when a real domain has
   a system without an API.
2. **A model in the executor.** Not in the first one (§4).
3. **A person as the executor (§8).** Kept in this ADR, built last. Without it, a system that forbids
   automation stays outside the gate.
4. **The terms record (§7).** Required, not a warning.
