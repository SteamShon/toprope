# Example: rules in front of an existing MCP server

Link: ③ works as built (an example for ADR-0052). A team's agent already calls a payments MCP
server (`payments_server.py`, a stand-in). That server refunds whatever it is asked. The refund
rules are in `shop.domain.yaml`:
- only `support` may refund;
- only within 7 days of purchase;
- an order is refunded once.

`toprope-proxy` puts those rules in front of the server. The agent connects to the proxy instead
of the server, and calls the same tools by the same names.

```bash
TOPROPE_TOKEN=t-sam uv run toprope-proxy --domain examples/proxy/shop.domain.yaml \
    --binding examples/proxy/binding.yaml --identity static:examples/proxy/tokens.yaml \
    --store sqlite:/tmp/shop.db --audit /tmp/audit.jsonl
```

`binding.yaml` says which tool is which action. `refund_order` is the declared action `refund`,
and `order_id` names the order it acts on. `get_order` is read-only. `wipe_orders` is not in the
binding, so the agent is never offered it.

A person confirmed the binding as it is: its `confirmed:` record names dana, when, and the hash
of its `upstream` and `tools`. The proxy serves only a binding whose record matches what it binds
now. A binding with no record, or one changed after it was confirmed (another target, `load:`,
`result:` or server command), is refused until a person confirms it again. The record was written
by a command, never by hand:

```bash
TOPROPE_TOKEN=t-dana uv run toprope-proxy --confirm-binding --domain examples/proxy/shop.domain.yaml \
    --binding examples/proxy/binding.yaml --identity static:examples/proxy/tokens.yaml
```

What the agent sees:

| Call | What happens |
|---|---|
| `get_order(O-3)` | passes through; written to the audit log, not checked |
| `refund_order(O-8, 10)` | refused: O-8 was bought 8 days ago (`within-window`); the payments server is never called |
| `refund_order(O-3, 500)` | allowed, and sent; the server refuses (more than the total); O-3 stays `paid` |
| `refund_order(O-3, 50)` | allowed, and sent once; the answer (`R-1`) comes back through `record_refund`, and O-3 is `refunded` |
| the same call again | not sent again: the same caller, tool and arguments are one call (or pass `idempotency_key`) |
| two refunds of O-3 at once, even from two proxies on one store | one at a time (locks beside the store): the second sees O-3 `refunded` and is refused |
| `refund_order(O-21, 10)`, an order only the server knows | read first with `get_order` (the binding's `load:`), recorded, then gated like any other |
| any gated call on an order | read again first: facts that changed on the server (days since purchase) are recorded before the gate decides; the stage stays the gate's own, and a different stage on the server is logged as drift |
| the proxy is killed, and the same call is asked again | told what was recorded; if it was allowed and never sent, it is sent now, unless the order's stage moved since; if the kill came during the call, it is held like one the server did not answer |
| the server does not answer | reported as such: it may or may not have acted, so read the order before calling again with a new `idempotency_key` |

How it works:
- The action `refund` declares the call `call: mcp:refund_order` (ADR-0028). The kernel decides
  first. Only an allowed call reaches the server, at most once by its effect id. The reply action
  records the answer.
- The proxy will not start when the binding, the server's tools and the declaration disagree. For
  example: a bound tool the server lacks, an action without the call, or an input the tool does
  not take.
- A call that goes straight to the payments server, past the proxy, is not governed. Take that
  access away from the agent.
- `read: true` is accepted only for a tool the server itself marks read-only (`readOnlyHint`).
- The proxy enforces only what a person confirmed: it will not start while the declaration has a
  `proposed` element (ADR-0041).
- `--store` is a SQLite file or a JSONL folder, never memory: the gate's record must outlive the
  process, and every proxy on the store shares lock files beside it. Stop every proxy on a store
  before you start one of another version there.
- Calls that change something go to the server one at a time. If the server takes several at once, say so
  with `upstream: {…, parallel: true}` (not for a `screen: true` server), and a person confirms the
  binding again. Calls on one object still go one after another. A call that waits 30 seconds for
  others is refused with "still running": ask again with the same key.
- With `batch: true` on a bound tool, the agent also gets `<tool>_batch`: up to 100 calls in one
  request, each decided and sent by itself, in the order given
  ([ADR-0075](../../docs/adr/0075-several-calls-in-one-request.md)). It is not all or nothing: a refused
  call does not stop the rest. The answer puts every call in `done`, `refused` (each reason once),
  `failed`, `unknown` or `not_tried`. It stops at a call that got no answer, and starts none after 60
  seconds. The same list sent again makes no call twice. Not for a read tool or a `screen: true` server.
- Every argument the agent may send is either checked by the gate and passed on by the effect's
  `with`, or not offered. An optional argument outside both is left to the server's default. A
  required one stops the start.
- An action only a person may take is refused for an agent, naming who may. Toprope has no
  waiting approval for a domain action yet (ADR-0052, decision 6).

## Drafting the binding from the server's tools

A person need not write the binding, the action's call or its reply by hand (ADR-0052 §7).
`toprope-import mcp` lists the server's tools and drafts them:

```bash
uv run toprope-import mcp "python examples/proxy/payments_server.py" --domain payments \
    --patch import.yaml --workspace toprope.payments.workspace.yaml \
    --binding-out payments.binding.yaml --questions q.yaml
```

- `refund_order` becomes the proposed action `refund_order` on an `Order` (its `order_id`, a
  whole word of the tool's name; `orderId` works too), with `amount` typed from the input schema.
  An argument written in camelCase becomes a snake_case param, mapped in the binding's `params:`.
  An enum of numbers stays a number, with a question. Its effect is `call: mcp:refund_order`, passing every
  argument on. The reply action `record_refund_order` (`external:kernel`) takes `ok` and the
  fields of the tool's output schema, and refuses when the server did not do it.
- `get_order` is read-only (`readOnlyHint`), so it becomes a read binding, and the `load:` of
  `refund_order`. An `Order`'s facts come from its output schema, when it has one.
- `wipe_orders` names no thing, so it is not drafted or bound: the proxy never offers it. Nor is
  a tool that creates a thing whose id the server assigns (`create_order(customer, total)`); a
  question asks which argument names it.
- Every cell is `undecided`, and every actor is `unassigned`. The questions name what a person
  decides: which thing, which stage moves, who may call.

The declaration goes through the change loop (`toprope-change`; see
[`examples/import/`](../import/)), and a person confirms it. The binding comes with each guess
commented and no confirmation. The proxy will not start on it until a person confirms it:

```bash
uv run toprope-proxy --check --domain payments.domain.yaml --binding payments.binding.yaml      # agree?
TOPROPE_TOKEN=t-dana uv run toprope-proxy --confirm-binding --domain payments.domain.yaml \
    --binding payments.binding.yaml --identity static:ids.yaml
```

`--confirm-binding` refuses an agent. It confirms only a binding the proxy would start with, and
records who confirmed it, when, and the hash of what it binds. A record anyone writes by hand
holds only while the binding is what it hashed; Toprope cannot tell who wrote the file, so keep
the binding where agents cannot write (as for the declaration's `status: confirmed`).

`tests/test_proxy.py` runs all of this in process. It also runs the real command over stdio in
front of the server as a separate process. `tests/test_import_loop.py` drafts the declaration
and binding from this server, takes them through the change loop, and checks that the proxy
would start.

## When the server holds the record (ADR-0062)

The payments server has its own console, where orders change without going through the gate. A
binding can name a list tool per object type:

```yaml
tools:
  list_orders: {read: true}
sync: {Order: {list: list_orders, id: order_id}}
```

When the list comes in pages, or under another field than `items`, say so, and with `query: true` the
agent also gets `list_orders_query` ([ADR-0076](../../docs/adr/0076-one-question-over-a-list.md)):

```yaml
sync: {Order: {list: list_orders, id: order_id, items: orders, page: page, pages: pages, query: true}}
```

It answers one question over the whole list, as the server has it now:
`{"where": {"status": "paid", "days_since_purchase": {"at_most": 7}}, "total": ["amount"]}` gives a count and a sum, and
`show` gives rows. If a page cannot be read it answers with an error, never with a part. To offer only the question,
leave `list_orders` out of `tools`.

A rule may limit a total over several orders with `sum()`. The console may have changed the others, so `before_sums: true`
there reads the whole list before each call whose rules add up its objects
([ADR-0077](../../docs/adr/0077-a-sum-in-a-rule.md)). It costs the agent no tokens and the server one more reading of the list for each
such call. A change between that read and the call is still missed. How to write the rule: [`domain-schema.md`](../../docs/domain-schema.md).

`toprope-proxy --sync` reads every listed order, from every page:
- A new order is recorded as the server's.
- A changed fact is recorded as read from the server.
- A different stage is **drift**: the stage stays the gate's, and a `DriftObserved` event records
  both stages.
- An order the server no longer lists is reported as missing, and is not removed.

```bash
uv run toprope-proxy --sync --domain shop.domain.yaml --binding binding.yaml --store sqlite:shop.db
```

It exits 1 when something drifted. Until a person decides, a gated call on that order is refused
with the fix. A refund on an order the console already refunded would otherwise run on a stage
that is no longer true:

```bash
TOPROPE_TOKEN=t-dana uv run toprope-proxy --resolve-drift O-3 --keep server \
    --domain shop.domain.yaml --binding binding.yaml --store sqlite:shop.db --identity static:tokens.yaml
```

- `--keep server` takes the server's stage as the gate's.
- `--keep gate` keeps the gate's stage, and lets calls through while the server still shows that
  same difference.

Either way the decision is recorded with who made it. An agent cannot resolve drift. `load:`
records drift in the same way when it reads an order before a call. `--sync` runs once; a
scheduler runs it as often as the domain needs. See `tests/test_proxy_sync.py`.

## A call that got no answer (ADR-0062 §3, ADR-0074 §2)

When the payments server does not answer a refund (a timeout, a dropped connection), or the proxy
stops during the call, the refund may or may not have happened. The proxy records each call as sent
before it sends it, so the call is then **unknown**. It never sends it again by itself, and
refuses further calls on that order, a timer's included: a second refund could pay twice. While
the order is held its stage is not compared with the server's, so the call is not taken for
drift. A tool can say how to find out:

```yaml
tools:
  refund_order:
    action: refund
    target: order_id
    read_back: {tool: get_order, done: "answer.status == 'refunded'"}   # a check over `answer` and `params`
```

```bash
uv run toprope-proxy --resolve --domain shop.domain.yaml --binding binding.yaml --store sqlite:shop.db
```

The proxy also reads it back by itself: right after the answer is lost, when something is asked of the order
again, and at each `--tick-every`. If the read-back shows that the call worked, the agent gets its answer. If it
does not, or the read no longer shows a field it showed before, the server may still be working on it, so the call stays unknown until `--resolve` or a person
decides. Say how long the server may take, and the proxy can settle that by itself too:

```yaml
    load: get_order          # read before each call: only an order as it was then shows that nothing happened
    read_back: {tool: get_order, done: "answer.status == 'refunded'", settle_after: 5s}
```

An order that is as it was before the call, that long after its answer was lost, was not refunded. With 10
seconds or less the proxy waits it out in the same call, and the agent is told to try again with a new key.
Choose a time after which the server never still acts: if it does, a second call may act twice.
It needs `load:`, and a call for which the order was not read just before (an action's second call, or one whose
reaction called the server first) still waits for a person.
`--resolve` waits for that time too; without `settle_after` it does not, so run it only once the server is done.

`--resolve` reads back each unknown call:
- **It happened:** its reply takes the read-back answer, and the order moves.
- **It did not:** the call is failed, its reply runs with `ok: false`, and the same refund can be
  sent again with a new key.
- **The read cannot tell:** it fails, or a value `done` compares is missing or of another type. The
  call stays unknown, and the command exits 1.
- **It happened, but the reply is refused** (it needs a field the read does not return, or a rule
  denies it): it stays unknown. The server changed and the gate has not recorded it. The next
  `--resolve` tries the reply again. What the server already answered is kept, so a later read
  never turns it into "did not happen".

A tool without `read_back` waits for a person:
`--resolve-unknown <effect> --happened yes|no`, with `--identity`. `toprope-run` lists the
call's status as `unknown`. A person's decision ends the hold, even if the reply is refused. When the
server itself answered that the call worked, only `yes` is accepted.

**A limit over several objects waits too.** If a rule of the action reads another object (through a link
or `referrers()`) with a call that is not settled, the new call is refused until it is: the limit would not
count it. With `parallel: true` that may be a call still running, so ask again. An object the decision does not read holds nobody. The agent is not told which object it is;
`--resolve` lists it. Three kinds of limit are not covered: a total a reaction keeps on another object (count
the parts with `referrers()` instead; a booking on an object whose own call is running waits for it), a reservation that starts only with the reply (add the stage in
between to its `while_in`), and the rules of a reply that itself calls upstream.

If the proxy stops after it allowed a call and before it sent it, that call holds its object too. Sending
it again with the same key sends it. Otherwise the next `--resolve` records that it did not happen
(`never-sent`), and does not send it: the system may have moved on since. Versions before `v0.4.0` did not
mark a call before sending it, so a call from before the store's first mark is taken as unknown instead. After
an upgrade, run `--resolve` once before anything else.

`--resolve` leaves a call that is still running alone, and `--resolve-unknown` waits for it to end.

An action's second call waits until its first is settled. It holds the object too. The next
`--resolve` sends it, or a person drops it with `--happened no`. `--resolve-unknown` opens no upstream,
so run `--resolve` after it. The object is read and checked for drift when the action is decided, and
not again before a call that waited.

A reaction that meets a held object is noted (`ReactionHeld`) and taken again by the next `--resolve`
or the proxy's tick after the hold ends, if its `when` still holds. If not, it is dropped
(`ReactionDropped`).

If a reply does not take `ok`, it cannot tell a call that failed from one that worked, so it runs only
for one that worked.

See `tests/test_proxy_unknown.py` and `tests/test_proxy_calls.py`.

## A system with no API: its screen (ADR-0074)

Some systems offer only a console. An MCP server that works that console (an executor) can be bound
like any other, with `screen: true`. Toprope ships no executor yet: this is what one is held to.

```yaml
upstream: {command: [python, console_executor.py], screen: true}
tools:
  set_price:
    action: change_price
    target: product
    load: get_product                 # required: what the page shows before the call
    result: {price: number}           # what the reply may take, from the read-back
    read_back:                        # required: what it shows after
      tool: get_product
      done: answer.price == params.price
      unchanged: [title]              # fields the call must leave alone
      settle_after: 2m                # how long the console may take to show a change
  get_product: {read: true}
```

**The executor's answer is not the result.** A success may have changed nothing, and an error may come
after the submit. So the proxy reads the object before the call, keeps the fields `done` and
`unchanged` look at, and reads it again right after:
- **`done` holds and every `unchanged` field is as before:** it happened. The reply takes what was read.
- **Everything is as before, the run ended, and `settle_after` has passed:** it did not happen. Without
  `settle_after`, a person decides that.
- **Anything else** (someone else's change, a run that gave no answer): the agent is told the call is not
  confirmed, and calls on the object are held. It is read again at the next call on that object, at
  each `--tick-every`, and by `--resolve`. If that never settles it, a person decides.

An executor that stopped before submitting (a sign-in page, a form that does not match) answers with
the structured content `{"submitted": false, "reason": "…"}`. Only that settles a call at once.

**A run may take longer than the proxy waits** (two minutes). It is then held: the proxy cannot say "it
did not happen" while the run may still land. An executor that can say whether a run ended lets it settle
by itself. Name that tool in the binding:

```yaml
upstream: {command: [python, console_executor.py], screen: true, run_status: run_status}
```

- **Every tool that acts takes the run's id as `run`.** The proxy fills it in, a new one for each call,
  and the agent does not see it.
- **`run_status(run)`**, read-only, answers `{"status": "running" | "ended" | "unknown"}`. With `ended` it
  may add `"submitted": false` and a `reason`, as the lost answer would have. The proxy asks before it
  reads the page back, until it hears `ended`. `settle_after` counts from then.
- **While it says `running`, the call stays held**, even if the page already shows the change: the run may
  do more, and would undo a later call.
- **An error does not say that the run ended**, so the proxy asks. An answer that is not an error does.
- **`ended` is a promise that the run can change nothing more.** Answer `unknown` when that is not sure: an
  id the executor does not know, or a run whose process died. A person then decides. Keep the run records
  on disk, since `--resolve` starts an executor process of its own.
- **Record `running` as soon as the call arrives**, even if it has to wait its turn, and answer
  `run_status` while a run is going. While it does not answer, the call stays held.

**Not sent at all:**
- The page already shows what `done` asks. A read-back could prove nothing.
- `done` cannot be read before the call, because a value it compares is missing. Say what that means:
  `exists(answer.refund_id) and …`.
- An `unchanged` field is not on the page.

If the object cannot be read just before a call (an action's second one, say), the call waits, and the
next look sends it. `--resolve` lists it under `waiting`. If the object moves to another stage first,
the call is not sent. A read tool should return the object's id, as `id` or as the field `sync` names:
an answer about another object is never used.

`done` may also compare with `before`, for a change that adds a record:
`answer.last_adjustment != before.last_adjustment and answer.last_adjustment_qty == params.add`. Where
an object may have no such record yet, begin with `exists(answer.last_adjustment) and
(not exists(before.last_adjustment) or …)`.

**The proxy does not start** when the gate could record what nobody read back. That is so when any
action that calls a screen's tool, a timer's included:
- sets a fact itself, or sends a handoff;
- moves the object to a stage its reply does not move on;
- creates an object;
- has a reply that records something without a precondition that needs `params.ok == true`: it also
  runs, with `ok: false`, for a call that did not happen.

A reply may set facts and then make the next call itself, since its own call is confirmed.

Prefer to keep the stage while the call is open. With a stage in between, a call that did not happen
leaves the object there, which then shows as drift for a person to resolve. A reaction or timer on such
a stage acts before the change is confirmed.

**A person records that the system allows it.** `--confirm-binding` asks where you checked the system's
terms (or give `--terms "<link or note>"`) and keeps it in `confirmed.terms`. Without it, a screen's
binding does not start. Toprope does not judge the terms.

**What Toprope cannot stop.** An agent that can reach the console itself goes around the gate. Do not
give an agent that works behind the gate computer use on a machine where the console or
`toprope-run` is signed in. Without `run_status`, a run that outlasts the proxy's wait stays
held until the page shows its change or a person decides.

See `tests/test_proxy_screen.py` and `tests/test_proxy_runs.py`.

## Measuring on a schedule (ADR-0062 §4)

Some facts come only from the server, and a domain wants them read on a schedule: an order's
total as the server has it, a balance, a count. Toprope does not include a scheduler. There are
two ways to do it.

**1. A timer, ticked by the proxy.** The upstream tools are reachable only from the proxy's
process, so the proxy ticks there. A timer's action calls a tool, and its reply records what
was read as facts:

```yaml
actions:
  measure:                       # only `system` takes it, so the agent is not offered get_order
    actor: [system]
    target: Order
    effects:
      - call: mcp:get_order
        with: {order_id: target.id}
        reply: record_measure
  record_measure:
    actor: [external:kernel]
    target: Order
    params: {total: {type: number}}
    effects:
      - set: {target.server_total: params.total}
timers:
  measure-paid: {on: Order, in_state: paid, after: {minutes: 0}, do: measure}
```

```yaml
tools:                           # in the binding
  get_order: {action: measure, target: order_id, result: {total: number}}
```

```bash
TOPROPE_TOKEN=t-sam uv run toprope-proxy --domain shop.domain.yaml --binding binding.yaml \
    --identity static:tokens.yaml --store sqlite:shop.db --tick-every 300
```

- The proxy ticks once at start, then every 300 seconds. Each tick takes its turn, as a
  gated call does, and is written to the audit log. It passes over an object whose call is running.
- A timer fires once per entry into its state (ADR-0059). A measurement taken again needs a
  stage to leave and re-enter, for example `measured` → `due` on a later timer.
- With `load:`, the object is read before a timer's call too, and drift stops it. A call that is
  held does not use up the timer: it fires at the next tick after the hold ends.
- A measuring call with no answer is recorded as unknown, as any call is (above).

**2. A scheduler outside Toprope** (cron, a workflow engine). It reads the server itself, then
calls a gated tool, or `toprope-run`, with its own identity. A declared action records the
result, and the gate checks who may record it. Use this path when the measurement needs work
the server's tools do not do, or when the scheduler already exists.

See `tests/test_proxy_tick.py`.
