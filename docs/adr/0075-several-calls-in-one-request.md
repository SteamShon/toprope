# ADR-0075: Several calls in one request, each decided by itself

- Link: ③ works as built (the same gate, for many calls at once); it also bears on what the gate costs · Status:
  **accepted**, 2026-12-29. Drafted by the assistant at the researcher's request ("어 진행해줘"). The
  researcher decided the three open points as recommended ("어 그렇게 해줘", at the end).
- Builds on: ADR-0052 (`toprope-proxy`), ADR-0060 §2 (operations), ADR-0062 §3 and ADR-0074 §2 (calls
  with no answer), ADR-0073 (read visibility). Changes no link or hypothesis.

## Context

The gate-cost measurement ([results](../experiments/gate-cost-results.md)) found that rules kept only in the
gate cost the large model 85% to 91% more on ten changes. Its reading 2 said: build operations as agent
tools first. The transcripts say otherwise.

**Where the cost comes from.** The agent sends its ten changes in parallel, in one turn, so there are no extra turns
to save. It pays to write each call out, to read each answer, and, with rules only in the gate, to send calls
that are refused and to read about 400 characters for each refusal.

**An operation is not the tool for this.** Its steps are fixed in the declaration, `system` takes them, and it stops at the
first refusal (ADR-0060 §2). "Make these ten changes, skip what is not allowed" is a list the agent writes, in its own
name, where a refusal must not stop the rest.

**A throwaway prototype was tried** on 2026-12-29, on the same simulated platform with rules only in the gate.
"Rules told" means that the tool's description lists the declaration's reasons. All runs were on the two bulk tasks.

| USD a run (runs) | Large: ten | forty | Small: ten | forty |
|---|---|---|---|---|
| Prompt only, no gate (round 4) | 0.0393 (5) | 0.1467 (5) | 0.0017 (5) | 0.0049 (5) |
| Gate as it is (round 4) | 0.0726 (5) | 0.2223 (5) | 0.0026 (5) | 0.0059 (5) |
| Gate, rules told | 0.0494 (3) | 0.1562 (3) | 0.0025 (5) | 0.0061 (5) |
| Gate, one request for many | 0.0396 (3) | 0.0953 (3) | 0.0009 (5) | 0.0019 (5) |
| Gate, one request for many, rules told | 0.0292 (3) | 0.0678 (3) | 0.0012 (5) | 0.0020 (5) |

- One request for many brings the gate to the cost of having none, or below it.
- With the rules told and one call per change, the small model left out allowed changes in 2 of 5 runs of
  forty. All other prototype runs made the right changes. In one of them the small model misreported.
- These are 3 to 5 runs on two tasks, enough to choose a design and not to claim a saving. The prompt-only platform has
  no tool for many changes; one that has would be cheaper there too.

## Decision

### 1. A binding may offer a tool for many calls
```yaml
tools:
  change_daily_budget:
    action: change_budget
    target: campaign_id
    batch: true              # also offers change_daily_budget_batch
```
- The proxy adds `<tool>_batch`. It takes `calls`, a list of what the tool itself takes, and an optional
  `idempotency_key`. At most 100 calls.
- It is off unless the binding says so, and a person confirms the binding as for any change (ADR-0052 §7).
- `check` refuses it for a read tool, for `screen: true` (each call may take minutes, and needs its own look),
  and where the server has a tool of that name.

### 2. Each call is decided and sent by itself, in the order given
- Each is an ordinary gated call by the same caller: its own rules, record, effect, read-back and drift check. No new way
  through the gate exists, and nothing in the kernel changes.
- A later call is decided on what the earlier ones did. With "at most 3 raised in a day", the first three in the
  list get the places.
- **It is not all or nothing.** What was done stays done, as in ADR-0015. The tool's description says so.
- Other callers may go in between, since each call takes and releases the locks as a single one does.

### 3. The answer is short, and leaves no call out
```json
{"done": [{"campaign_id": "C-101", "daily_budget": 1300}],
 "refused": [{"why": "A holdout campaign's budget is never changed.", "campaign_id": ["C-103", "C-107"]}],
 "failed": [], "unknown": [], "not_tried": []}
```
- `refused` groups calls by the reason and gives it once. It shows no more than the single call's refusal does (ADR-0073).
- `failed` is what the server refused. `unknown` got no answer and is held (ADR-0074 §2).
- Every call is in exactly one list. When one object has several calls, each entry also gives its place in the request.

### 4. It stops when the server stops answering, or after a minute
- After a call sent here that got no answer, or a read that got none, the rest are `not_tried`: the next would likely
  wait 120 seconds too. A call that was already unknown before this request does not stop it: nothing waits for it.
- After 60 seconds no new call starts, since the agent's own client may give up on a long one.
- `not_tried` calls were never sent. The agent asks for them again.

### 5. Asking again never does a call twice
- Each call gets its own key. Without an `idempotency_key` it is the key the single tool would give the same
  arguments, so a single call after the request does not repeat it either.
- With one, the key is made from it and the call's arguments, not its place. The agent may send the whole list again,
  or only what was not tried, with the same key.
- **The same call twice in one list needs its own `idempotency_key` for each**; otherwise nothing is sent. Nor may two calls on one object share a key. (As first
  accepted, the second counted as "the second". The review of the code showed that an agent asking only for that one
  again, as the answer told it to, was told it was done though it was never sent.)

### 6. The tool tells its rules
- The description of `<tool>_batch` lists the reasons of the action's own rules, as `toprope-server`'s tools do.
- The single tool's description stays the server's own: telling the rules there made the small model leave out allowed
  changes.

## Consequences

- **How it is judged.** The gate must never do a call twice, never leave one out of the answer, and decide each as the
  single tool would. Tests compare one request with the same calls one by one, on every rule kind, with a server that
  stops answering in the middle, a process killed in the middle, and two agents at once.
- **Then it is measured**, with the readings fixed first: `gate` with it costs at most 10% more than `prompt` on the two
  bulk tasks, and breaks no rule. This needs a new budget; $40 was agreed and about $38 is used.
- **More is done before anyone looks.** One request may make 100 changes. A rule that counts, or `requires: human`,
  still holds each one back.
- `toprope-server`'s own tools do not get this yet. The same shape would fit when a domain needs it.

## Rejected

- **Operations as agent tools, now.** They suit a fixed procedure over several objects, and may still come when a domain
  declares one that its agents start. They do not lower this cost.
- **Decide all first, then send.** It could refuse the whole list at once, but rules read what earlier calls change, and
  the server may answer differently from what was planned.
- **One upstream call for many**, where the server has such a tool. One lost answer would leave every object
  unknown, and the server may do a part.

## The three points, decided on 2026-12-29 as recommended

1. **After a call with no answer, stop or go on?** Stop (§4). Going on would finish more when only one object
   is stuck, but may hold the agent for minutes.
2. **Tell the rules in the description?** Only for the new tool (§6).
3. **Off unless the binding asks?** Yes (§1), since a person confirms what agents may do at once.
