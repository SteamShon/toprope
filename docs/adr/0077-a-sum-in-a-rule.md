# ADR-0077: A sum in a rule

- Link: ② model is right (what a domain can state); it also bears on ③ (what the harness and TLC check) · Status:
  **accepted**, 2026-12-29. Drafted by the assistant at the researcher's request ("sum 규칙 ADR 초안 써줘"). The researcher
  decided the three open points as recommended ("어 추천대로", at the end).
- Extends: ADR-0059 (quantifiers; its §3 left the sum out "until a domain states the rule"). Builds on: ADR-0062 (another
  system holds the record), ADR-0069 §3 (facts a rule may trust), ADR-0074 §2 (a rule waits for the calls it reads), ADR-0076
  (reading a whole list). Changes no link or hypothesis.

## Context

**A limit on a total cannot be stated today.** `count(XS, x, P)` says "at most 3 campaigns raised a day", but not "the day's raises
add up to at most 5,000". Two domains have now asked for it: the pending buys' total (ADR-0059, Context) and the ad budgets here. It
is the limit people most want on an agent that spends money, and the one an agent sees least: no single call breaks it.

**What a prototype showed (2026-12-29, thrown away).** `sum(XS, x, E)` added to the evaluator and the TLA+ export took about 15
lines. The rest was tried, not assumed:

| Tried | Result |
|---|---|
| Three calls at once, each fine alone, room for one (`parallel: true`) | one went through, and the total ended at the limit |
| A call with no answer, then a call on another object under the same sum | the second is refused until the first is settled (ADR-0074 §2, as built) |
| Two of three linked objects not in the gate's record | **allowed: 40 + 10 + 10 under a limit of 40.** Links to an unknown object are dropped, so the sum is low |
| Another object changed in the console since the gate last read it | **allowed: 60 under a limit of 40.** `load` reads only the call's own object |
| The reply does not record the new value | **allowed: 41 under a limit of 40.** The gate's sum never moves |
| The same object twice in a link's list | added twice |
| `0.1 + 0.2 <= 0.3` | false |

So calls through the gate already keep a total. What is not safe is a sum over facts the gate lacks, or that are old. **A sum that is too low
looks like room.**

**The third row holds for rules people can write today.** With four campaigns raised and two of them not in the record,
`count(target.account.campaigns, c, c.raised_today == true) < 3` gives true, and `all(…)` passes over the missing ones.

## Decision

### 1. The form
```yaml
preconditions:
  - id: day-total
    check: "params.change <= 0 or
      sum(target.account.campaigns, c, c.daily_budget - c.morning_budget, c.raised_today == true) + params.change <= 5000"
    reason: The raises of one day add up to at most 5,000.
```
- `sum(XS, x, E)` adds `E` for every item. `sum(XS, x, E, P)` adds it for the items where `P` holds: the pending buys are a part of all buys.
  `x` is bound as in `all`, `any` and `count`.
- An empty list gives `0`. A null list, an `E` that is not a number (null included), or a `P` that is not a boolean fails closed. An object that is
  named twice is added once.
- Decimals are added as they are written, so `0.1 + 0.2` in a sum is `0.3`.
- It may stand where a quantifier may: preconditions, a policy's `check` rules, cross invariants, a reaction's `when`. `referrers()` stays out of
  ordinary invariants. A binding's read-back (`done`) does not take it.
- The language has no calendar day. "Today" is a fact the domain holds, as `raised_today` and `morning_budget` are here.

### 2. A sum is never taken over a part
If a link names an object that the gate has not recorded, `sum` fails closed, and the refusal names the object and the fix (`toprope-proxy --sync`).

### 3. The other objects are read too
`load` reads the call's own object before the decision. For a rule that sums over others, the binding may ask for the same for them:
```yaml
sync:
  Campaign: {list: list_campaigns, id: campaign_id, items: campaigns, page: page, pages: pages, before_sums: true}
```
- Before a call whose rules sum over campaigns, the proxy reads the whole list (ADR-0076) and records what changed, as `--sync` does. If it
  cannot be read whole, the call is refused and nothing is sent. A `<tool>_batch` reads it before each such call as well.
  - **Changed on 2026-12-29, decided by the researcher.** At first a batch read it once, before its first call. Preparing the
    [measurement](../experiments/gate-sum-design.md) showed what that missed: a campaign raised by 400 was made in the console during a batch of four,
    and the batch passed a limit of 1,000 by 200, where the same four calls made one by one kept it. Reading each time costs no tokens. It costs the
    server one reading of the list for each call, and the time of it.
- Without `before_sums`, `check` prints a warning that such a rule trusts the last `--sync`.
- **Changed on 2026-12-29, decided by the researcher.** Building §1 showed that this was not enough: what the gate reads from a server was
  recorded without its links, so a campaign made in the console was in no account's list, and in no sum, however often the list was read.
  - **Links are recorded too.** Where the server's answer has a field named as a link of the object to one other, with the id of one
    recorded here (`account: A-1`), it is recorded as the properties are. Anything else there, such as a name, leaves the link as it was.
    A list for a link to many is not recorded: it may hold a part, and the total would come out low.
  - **`referrers('LINK', OBJECT)`** gives the objects whose `LINK` names `OBJECT`: `sum(referrers('account', target.account), c, …)` is every
    campaign of the target's account. Without `OBJECT` it is the object the check is about, as before. An `OBJECT` that is not recorded fails closed.
  - With `before_sums`, a row that does not name a recorded object by the link the sum follows is refused: it may belong to the sum, and
    nobody could tell. So the accounts are to be recorded too.
  - A row of an object with a call the server has not answered is not recorded, here and in `--sync`: it may be from before that call.
  - A sum over a kept list (`target.account.campaigns`) still adds what the list names. `check` warns that a new object is in it only
    when something records it there, and names the `referrers()` form.
- This costs one read of the list per call whose rules add up, in time and server calls, not in tokens.
- A change in the console between that read and the call is still missed, as it is for the call's own object today.

### 4. The checks that tell a person the rule is wrong
- **`sum-never-moves`** (declaration check, a warning): no action sets a property the sum adds. That is the fifth row above.
- **The limit is reached.** For a comparison with a sum, the harness tries the param at the limit and one past it, and warns when it finds no
  example of both. Today a skipped rule is caught, but nothing says whether the limit itself was ever tried.
- **A new mutant** leaves one object out of the sum. A harness that does not notice has too few objects in its examples, and says so.
- **A refusal shows the numbers** (`the sum is 4,800, and 400 more would pass 5,000`), if the caller may read every property in it (ADR-0073).

### 5. TLC
- `sum` over whole numbers is modeled wherever quantifiers are, which is the joint model (ADR-0060 §3). The prototype's export of a cross
  invariant was written, but TLC itself was not run: it runs only in CI.
- An action whose rule goes over two links (`target.account.campaigns`) is left out of the model today, for `count` too, and the report names
  it. So for the rule in §1, TLC would check nothing at first (point 3 at the end).
- **Since then (2026-12-29)** the joint model follows paths of several links and models `referrers('LINK', OBJECT)`, so the action is no longer
  left out. TLC checks it where the total is also a cross invariant; a declaration with only the precondition gives it nothing to check.
- Decimals are left out. So are numbers over 2,147,483,647, which TLC cannot hold: a budget in won can reach that. The report names both.

## Consequences

- **All calls under one sum go one at a time.** While one is not settled, the others are refused (ADR-0074 §2). That is what keeps the
  total, and it makes `parallel: true` useless within one account.
- **As a cross invariant, the rule can be broken by the server's own answer**: in the prototype the harness found that recording the platform's
  reply may pass the limit. A limit on what agents do is a precondition. An invariant is for a total that must hold whoever acts.
- **How it is judged.** Tests on random objects and calls, with calls at once, unanswered, and changed in the console between them, compare the
  total on the server with the limit. Each row of the table becomes a test, and each must fail against the prototype's behaviour where that was wrong.
- **Then it is measured**: two agents under one limit on a sum, `prompt` against `gate`, with the reading fixed first.

## Rejected

- **A total kept on another object by a reaction.** It can be stated today, and ADR-0074 §2 says why not: the open call is on the part, not on the total.
- **`max`, `min`, `average`.** No domain has stated a rule that needs them.
- **Taking a missing object as 0.** It is what the prototype did.
- **An exact total against the console** (a lock on the server). The server would have to offer it.

## Not this

- **A sum over history** ("spend in the last 7 days") stays a measurement the domain's tool records (ADR-0059 §3).

## The three points, decided on 2026-12-29 as recommended

1. **Should `count`, `all` and `any` also fail closed on an object the gate does not know?** Yes, in its own PR before this one. It is
   the same fault, in rules already written. A rule that passes today over a missing object would then be refused, with the fix.
   The form without a predicate, `count(XS)`, stays: it is used for "at least one", where leaving out is the safe side.
2. **Read the others before each such call only if the binding says so, or always?** Only if it says so, with the warning. The
   list may be long, and a team whose console nobody else uses does not need it.
3. **Must TLC cover the rule in §1 in the same work?** Not at first. Ship it with the harness's checks, say in the report that the
   action is left out, and then widen the model to two links. That also brings in the `count` rules left out today.
