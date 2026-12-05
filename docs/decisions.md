# Decision records (ADR-0072)

A decision is a change to facts or rules, made from facts (ADR-0070). Toprope records each one in
the commit store, next to the rule commits, with one rule for all of them: only a person confirms.

## The record

| Field | Holds |
|---|---|
| `question` | what was asked, in the asker's words |
| `facts` | each fact used: `coordinate`, `source`, and `as_of` (an ISO time). The record links to the fact; it does not copy it |
| `decided_by` | the person who decided |
| `changes` | what it changed, each `{kind, ref}`: `commit` (a commit in this domain's store), `binding` (a binding change, ADR-0071), `fact` (a fact in the organization's map, by its id) |
| `evidence` | pointers, as ADR-0041 types them (`interview`, `source`, `check`, `event`, `approval-run`), plus `discussion` (a chat thread, a pull request) |
| `recorded` | `when-made`, or `after` when it is captured later from where it was left |

Toprope adds `id` (`d1`, `d2`, … per domain), `by` and `by_kind` (who recorded it), `status` and `at`.

## Who records, who confirms

- A person's record is `confirmed`.
- An agent's record is `proposed` until a person confirms it. An agent cannot confirm.
- The file `.toprope/commits/<domain>/decisions.jsonl` is append-only: a confirmation is a line of
  its own, and nothing is rewritten.

## Reading

```
toprope-commits decisions DOMAIN [COMMIT]
```

lists the decisions recorded for a domain, oldest first, with their confirmations folded in; with a
commit, only those that changed it. A decision on a binding or a fact may be recorded under a name
that has no commits.

From Python: `CommitStore.decide(...)`, `confirm_decision(...)`, `decisions(...)`.

## Not yet

- A kernel service for agents to draft records (the self domains would declare it first).
- Binding changes as decisions, capture after the fact, and `missing-source` signals: the next
  parts of ADR-0072.
