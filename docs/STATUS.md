# Status

Link: none (enabler). A snapshot of what is done and what is left, and nothing else. History
lives in git, the PRs and the ADRs (`git log -- docs/STATUS.md` shows which PR last changed
this page); plans live in [`roadmap.md`](roadmap.md) and the milestone and experiment docs.
Every PR into `develop` or an `umbrella/*` branch fixes any line here it makes untrue, or says
why not; each release trims it ([`AGENTS.md`](../AGENTS.md), "Progress").

Updated: 2026-12-01 · Cleaned for release: `v0.2.0`

Legend: ✅ done · 🟡 in part · ⬜ not started

## Summary

| Milestone | Link | Status | Note |
|---|---|---|---|
| M0a thin slice | none (enabler) | ✅ | in `v0.2.0` (its own `v0.1.0` tag was never pushed) |
| M1 self-compile | ① ⑥ pilot, no verdict | ✅ | closed ([`M1-report.md`](experiments/M1-report.md)); raw run records in git history, out of the tree (ADR-0055) |
| U usability before M2 (ADR-0049) | none (enabler) | 🟡 | the four themes are in; the targets are not measured yet (below) |
| M0b surfaces and effects | none (enabler) | ⬜ | |
| M2 dogfood | ③, ① provisional, ② observed | 🟡 | the grader and the paper-trading setup are built; the researcher is moving M2 to a data-loading domain (below) |
| M3 shared language | ④ | ⬜ | |
| M4 evolution | ⑤ | ⬜ | |
| M5 handoff and release | ⑥ (partial) | ⬜ | |

No link has a verdict yet: every row of the README
[claim-status table](../README.md#claim-status) is `untested`.

## Shipped in `v0.2.0`

One line per area; the PRs and ADRs hold the detail.

- **M0a thin slice** (#15): the kernel, the declaration language, the generated harness, MCP serving.
- **M1 self-compile** (#81, #99, #114, #121, #135, #143, #150–#162, #178, #188): the self domains
  run Toprope's own change loop; the TLA+ cross-check (ADR-0043); M1's findings and recheck.
- **Usability, themes 1–4** (ADR-0049, #196–#258): the change loop as one command and one
  approval; `toprope-init`, `toprope-try`, templates and the tutorial; choice questions and
  decision reports in the interview; `toprope-import` and `toprope-proxy` (ADR-0051, ADR-0052, ADR-0053).
- **M2's grader** (#249) and **M2's paper-trading setup** (ADR-0054–ADR-0058, #261–#275).
- **Framework primitives** (ADR-0059, #276): quantifiers, `referrers()`, timers, reactions.
- **State across objects** (ADR-0060, #280): cross invariants, operations, the joint explorer,
  attached implementations, the `--ci` report.
- **Boundaries, reactions and timers in TLC, handoffs explored** (ADR-0061, #285).
- **When another system holds the record** (ADR-0062, #289): sync and drift, reservations with
  `blocks`, unknown outcomes, `--tick-every`.
- **Gap signals** (ADR-0063, #295): `toprope-gaps`, `builds_on`, export by a person.
- **Verifying kinetic ontologies** (ADR-0064, #300): `docs/ontology-terms.md`, `toprope-verify`
  and its report schema, `osdk`, `linkml` and `shacl` imports, `toprope-export linkml`.
- **A dependency of other repositories** (#305–#308): the work log, the `package` check,
  Apache-2.0 with a CLA (ADR-0065).

## Usability before M2 (ADR-0049, link: none)

What is left of ADR-0049, with its targets as ADR-0053 restated them:

| Item | Status | PR |
|---|---|---|
| F2, time to a first enforced rule, on ADR-0053's named path, run by a newcomer the researcher finds ([`U-f2-first-rule.md`](experiments/U-f2-first-rule.md)) | 🟡 | #200 |
| F1 measured again on the changes since theme 1's merge, once five are approved, three of them low risk ([`U-f1-remeasure.md`](experiments/U-f1-remeasure.md)) | ⬜ | #258 |
| ADR-0051 §4–5: a source's lifecycle as a Sources domain (proposed, for the researcher) | ⬜ | |

## M2 dogfood (ADR-0054, link: ③, ① provisional, ② observed)

| Item | Status | PR |
|---|---|---|
| The checklist grader, validated for consistency on M1's combined run (noise 0.02 of recall, within 0.05) | ✅ | #249 |
| The paper-trading setup: spec, preregistration frozen, held-out items sealed, `toprope-import mcp` with keys, `*` in the check language, `toprope-proxy` for Alpaca | ✅ | #261–#275 |
| The grader frozen with M2's instruments; its validity against the expert's labels | ⬜ | |
| **M2's domain.** The researcher is moving M2 from paper trading to a data-loading and versioning domain, declared in a separate repository that depends on a Toprope release. An ADR superseding ADR-0054 decides it; the preregistration and the held-out items are then set again for the new domain, the items by the researcher | ⬜ | |

## Approvals and fan-out (umbrella `umbrella/approvals-and-fan-out`, ADR-0066, link: ① ③)

What a change flow between teams needs from Toprope: every team signs off, and the work reaches each
object it touches.

| Item | Status | PR |
|---|---|---|
| ADR-0066: the harness reaches every action; approvals with `from_each`; fan-out steps | ✅ | |
| The harness: actions on objects with no matrix get cases; string candidates include role names and the world's strings; an `admit` case meets a failing precondition by a param or one property of the world; preconditions read `referrers()` while planning | ✅ | #312 |
| Approvals (ADR-0015) with `from_each`: `pending` until met, counted by people, reset on change; harness sequences and mutants; joint explorer moves; left out of TLA+ with a signal | ✅ | #313 |
| Fan-out steps (`for_each`, `from`, `item`): each item keyed, resumable, explored; left out of TLA+ with a signal | ✅ | #314 |
| The recall example (`examples/recall/`), the schema and the docs; the harness copies the objects that point at a case's instance | ✅ | #315 |
| The harness expects reservation refusals (`blocks`, `capacity`); a blocked case also runs unheld, so the cell is still tested | ✅ | this PR |

- **The harness reaches every action.** An action on an object with no matrix is taken by each role,
  like a matrix cell whose answer is "allowed". Where the default params fail a precondition, an
  `admit` case tries one string param with the role names and the world's strings, or else one
  property of the target, keeping every invariant, so the action's effects are checked. The planner
  now gives `referrers()` the world's objects; before, every precondition using it failed while
  planning, so no case reached the action. The joint explorer also acts on objects with no matrix.
- **Approvals are built.** `approvals: {count, from_role}` and `{from_each: [...]}` (or both), with
  `within`. A call that does not complete them appends `ApprovalRecorded` and answers `pending`;
  the gate decides it after every other check, invariants included. An approval counts once per
  person (an agent's is its principal's), only toward the same params, and any change to the object
  resets them. The harness runs each sequence (approve in turn, approve twice, a change in
  between); three mutant operators (`skip-approvals`, `lower-count`, `drop-approver`) must be
  caught. The joint explorer takes each approval as a move. TLA+ leaves such an action out
  (`tla:approvals`).
- **Fan-out steps are built.** A step with `for_each` and `from` is taken once per item of the set,
  read from the `from` object when the step is reached, with `item` bound. Each item's key is
  `op:<run>:<k>:<item>`, so a resumed run writes no item twice; an empty set passes the step. The
  execution and the joint explorer share one reading of a step (`semantics/fanout.py`); the
  explorer can stop or fail after each item. TLA+ leaves such an operation out (`tla:fan-out`).
- **The harness copies referrers with each case.** A case runs on a copy of its instance; the world's
  objects that link to the instance are now copied to link to the copy, so `referrers()` reads
  what the case was planned from. The recall example found this.
- **The harness expects reservation refusals.** A case expected to succeed is expected `denied:
  reservation` where the world's objects hold its target against a `blocks` action, or its claim
  meets a key at `capacity`. A blocked case also runs on the same instance with nothing holding
  it (`unheld:`), where its checks still pass, so the cell itself is still tested.

## M0b, M2 to M5

Not started. Plans: [`roadmap.md`](roadmap.md).

## How the self domains run

- `toprope-run --composition domains/toprope-self.composition.yaml --member <m>` runs the whole
  loop (commands in [`workflow.md`](workflow.md)). Each member's events go to its own
  append-only log, `domains/<domain>/events/`, kept in git; example objects never go into it.
- You are your git email, looked up in `toprope.identity.yaml`. An agent on your machine has
  your git email too; an `agents` entry applies only to an agent with its own email. Actions
  that require a person also ask on your terminal: a guard against mistakes, not a boundary.
- `toprope-run` reports what a command set off (`then`): each kernel call, its reply, the
  object a creating reply made (for example the new commit's id), and each handoff.
- From a cloud session, the researcher's own steps (freeze, confirm, approve, deploy) are
  committed as a human request and run after the researcher approves the run in GitHub
  (ADR-0039, #95); first used for real in #96 (both self-domain Drafts opened, recorded as
  the researcher, the approval run in the commit).
- Approving a change is `commit_draft`, `check_commit`, `approve_commit` (there is no `ship`
  shortcut any more); `confirm_all_proposed` confirms every proposed element at once. Reads
  are `toprope-commits` (branches, log, diff, checks, deployed).

## Next

1. Make `tla` and `cla` required checks (`v0.2.0` is released and tagged).
2. M2's new domain: the researcher's refined spec and a separate repository; an ADR superseding
   ADR-0054; the preregistration and held-out items set again.
3. The gaps the first declarations of the data-loading spec and of a seam between teams (both kept
   outside this repository) showed in Toprope. The harness reach, approvals and fan-out are built
   in umbrella `umbrella/approvals-and-fan-out` (ADR-0066). Left:
   - a precondition that compares an instance's id with a stored string disagrees with the
     harness's copies (objects that link to it are now copied; other stored ids are not);
   - TLC's trace for an operation with a string param does not replay;
   - TLC does not model approvals or fan-out yet (`left-out` signals);
   - the small world grows with one person per role, so a state behind `count: 2` approvals is
     reported unreachable from the examples (the recall's `closed`);
   - identities from outside (a GitHub user to an actor).
4. ADR-0049's left items (above).
5. Before outside contributions: the CLA's text, `cla` as a required check, and a one-line
   trademark policy (ADR-0065).
6. When a domain is shared by several people or agents: its event log moves from git to a
   database (`--store postgres:DSN`), through a new ADR superseding decision 29A for that case
   (decided 2026-11-06).
7. ADR-0042's follow-ups in later milestones: read visibility enforced (M0b), `confirmed_at` and
   `review_by` warnings (M2), goals and expected outcomes (M4).
8. A probe's starting state written as conditions on objects and generated by searching the
   actions, instead of a hand-written setup per probe (an ADR; decided 2026-11-06).

## Left from reviews

Each item names the PR it came from and the review date. The PR that resolves an item deletes
it; each release's cleanup PR handles items older than one release. At `v0.2.0` (the first
release after M0a) every item below is still true and none is resolved, so all are kept.

- Examples (`world.fixtures`) carry no provenance in schema v1, so an example an agent adds from an answer is never confirmed by a person; the answer log keeps it. A schema change (provenance on fixtures, and the review listing them) needs an ADR (#220, 2026-11-10)
- `toprope-proxy` (#240, review 2026-11-10): a binding's confirmation is a record in the binding file
  (who, when, the hash of what it binds), so it fails on any change, but an agent that can write
  the file can also write a record; a signature, or the record in a log only a person's action
  appends to, would close that. Until then the binding is kept where agents cannot write.
- The `rules` extractor (#228, review 2026-11-10) reads only sentences with a binding word:
  imperatives without one ("Keep PRs small") are missed, and some descriptive sentences ("these
  cannot be enforced") become questions. A sentence parser, or a model behind the same port, could
  do better; the interview covers the gap until then.
- `toprope-proxy` (#235, review 2026-11-10): the store lock has no timeout, so a hung upstream holds
  every proxy on the store.
- `toprope-proxy` (#230, review 2026-11-10): an upstream reached by URL (streamable HTTP) is not
  tested yet. Upstream tools are registered in one process-wide table, so `validate_domain` in a
  process that runs a proxy also knows them. The proxy serves over stdio only, with a static
  identity map (M0b brings HTTP serving and identity providers).
- The Ossie extractor (#226, review 2026-11-10) takes a stage field's first enum value as `initial`
  and keeps a stage field optional if the source does; the interview asks which stage comes first,
  but the draft does not mark the guess. Auto Ontology's certification does not reach the draft
  (its Ossie export drops it; a reader for its REST API could carry it).

## Open questions

- The README now calls brownfield the case Toprope designs for, but the first brownfield adapter
  is planned for M0b, after M1, and M2 does not require one. Make brownfield an actual priority
  (move the adapter earlier, or a brownfield M2)? That would need an ADR changing the roadmap
  order (#102)
- An agent on the researcher's own machine runs with the researcher's git email, so it acts as
  the researcher for every action that does not require a person. Accept this for M1 (the
  decision 30A trust model), or give local agents their own identity? (#85)
