# Decision records (ADR-0072)

A decision is a change to facts or rules, made from facts (ADR-0070). Toprope records each one in
the commit store, next to the rule commits, with one rule for all of them: only a person confirms.

## The record

| Field | Holds |
|---|---|
| `question` | what was asked, in the asker's words |
| `facts` | each fact used: `coordinate` (`Object.property` or a name in the domain, or `<scheme>:<path>` in the organization's map; anything else is refused), `source`, and `as_of` (an ISO time). The record links to the fact; it does not copy it |
| `decided_by` | the person who decided |
| `changes` | what it changed, each `{kind, ref}`: `commit` (a commit in this domain's store), `binding` (a binding change, ADR-0071), `fact` (a fact in the organization's map, by its id) |
| `evidence` | pointers, as ADR-0041 types them (`interview`, `source`, `check`, `event`, `approval-run`), plus `discussion` (a chat thread, a pull request) |
| `recorded` | `when-made`, or `after` when it is captured later from where it was left |

Toprope adds `id` (`d1`, `d2`, … per domain), `by` and `by_kind` (who recorded it), `status` and `at`.
It also adds `warnings`: each fact coordinate the domain's current declaration (`main`, else the work
head) does not name, as `Object.property`, an object or an action. A coordinate with a scheme
(`map:team/growth`) is the organization's map's and is not checked here; a domain with no commits
has nothing to check against. A warning does not refuse the record.

## Who records, who confirms

- A person's record is `confirmed`.
- An agent's record is `proposed` until a person confirms it. An agent cannot confirm.
- The file `.toprope/commits/<domain>/decisions.jsonl` is append-only: a confirmation is a line of
  its own, and nothing is rewritten.

## Captured after the fact (ADR-0072 §2)

Many decisions are already made in a chat thread or a pull request. An agent may draft a record from
one, with `recorded: after`; such a record must cite where it was left as `discussion` evidence, a
link (`https://…`), or it is refused. Like every agent write it stays `proposed` until a person
confirms it, so the decisions left in chat enter the base without a meeting, and none enters
unreviewed.

`toprope-commits decisions DOMAIN --proposed` lists the drafts waiting for a person.

## Reading

```
toprope-commits decisions DOMAIN [COMMIT]
```

lists the decisions recorded for a domain, oldest first, with their confirmations folded in; with a
commit, only those that changed it. A decision on a binding or a fact may be recorded under a name
that has no commits.

From Python: `CommitStore.decide(...)`, `confirm_decision(...)`, `decisions(...)`.

## A binding change is a decision

A binding (ADR-0071) says which team holds a role, which system runs an action, which source a fact
is read from, and which running parts carry a unit (`runs_on`). Changing one is a decision. The
change check, given two declarations loaded through bindings, lists each key the binding changed
(`runs_on.refund_order`, `roles.support`) under its `capability` check:

- a **warning** when no decision names the new binding or that key: record one whose `changes`
  hold `{kind: binding, ref: <binding>@<content>#<key>}` for that key, or `<binding>@<content>`
  for every key the edit changed; the warning prints both;
- **info** naming the decision (and whether it is confirmed) when one does.

The ref is the binding's name and a hash of its roles, actions, observed sources and `runs_on`, so a
decision names the exact binding it chose. From Python:
`change_check(new, old, decisions=store.decisions(domain))`; `toprope.check.bindings` has
`binding_changes` and `binding_ref`.

On the commit path, commit the declaration with its binding (`CommitStore.commit(decl,
binding=...)`; through the kernel's `commit`, name it as `binding:` in `toprope.workspace.yaml`,
next to `domain:`). The binding is kept with the commit and
checked against the declaration; a binding-only change is a commit of its own; `check_commit`
reports its changes against the domain's decision records.

## Not yet

- A kernel service for agents to draft records (the self domains would declare it first).
- `checkout` writes a commit's declaration back, not its binding: restore the binding file from git.
