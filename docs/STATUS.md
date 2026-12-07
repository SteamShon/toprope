# Status

Link: none (enabler). A snapshot of what is done and what is left, and nothing else. History
lives in git, the PRs and the ADRs (`git log -- docs/STATUS.md` shows which PR last changed
this page); plans live in [`roadmap.md`](roadmap.md) and the milestone and experiment docs.
Every PR into `develop` or an `umbrella/*` branch fixes any line here it makes untrue, or says
why not; each release trims it ([`AGENTS.md`](../AGENTS.md), "Progress").

Updated: 2026-12-07 · Cleaned for release: `v0.3.1`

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

## Shipped in `v0.3.1`

- **TLC says what it did not check** (#319–#321): fan-out steps are modeled; a check is `checked in
  part` when left-out moves reach an invariant, `checked, but never took …` when a move is never
  taken, and `broken at the start` when the world as declared breaks an invariant. None of them
  passes.

## Shipped in `v0.3.0`

- **Every team signs off, and work fans out** (ADR-0066, #311): the harness runs every action,
  matrix or not, and expects reservation refusals; `approvals` (with `from_each`) answer `pending`
  until met; operation steps fan out with `for_each`; `examples/recall/`. TLA+ leaves approvals and
  fan-out out, with `left-out` signals.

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
| **M2's domain.** ADR-0067 (accepted): M2 runs on the domain package the researcher builds at work, kept outside this repository; the data-loading domain becomes a second domain. ② is judged by people in the company (a labelled Q&A evaluation); seeds are change requests on the overlay and the package's data; the UI is Toprope's, generated from the declaration. Next: the roadmap and the M2 design rewritten, ADR-0068 for the UI's first slice (accepted; built as an umbrella next), then the researcher's preregistration | ✅ | #324 |

## The shell's first slice (umbrella `umbrella/shell`, ADR-0068, link: ③ ④)

The UI M2 gets from a company's declaration: `toprope-shell`, plain HTML over the gate, on a
developer's machine and on a shared company host.

| Item | Status | PR |
|---|---|---|
| Server, sign-in (static, git, JWT; session cookie, per-session form token), home and lists | ✅ | #327 |
| Detail: fields, links, referrers, history, actions allowed or refused with the reason | ✅ | #328 |
| Action forms, pending approvals, operation runs | ✅ | #329 |
| The `shell` harness level (parity with the model) | ✅ | #330 |
| A base representation's views and forms; docs | ✅ | #331 |

- **`toprope-shell` serves a declaration.**
  - **On this machine** (`127.0.0.1`), a person signs in with a token or the git identity, into a
    session cookie (`HttpOnly`, `SameSite=Strict`).
  - **On a shared host** (`--host`), only `--identity jwt` is accepted, and the company's sign-in
    proxy sends the bearer token on every request.
  - **Who may use it:** agents cannot sign in; they use MCP.
  - **Form posts** carry a per-session token. A sign-in posted from another origin is refused.
  - **Pages** cannot be framed or cached, and run no script.
  - **Views:** the overview (each object type, counted by state) and the lists (the declared
    fields, filtered by state) are generated from the declaration.
- **The detail page** shows an object's fields and links, the objects pointing at it, its history
  (approvals included), and each action as allowed or refused. A refusal's code and reason are
  the gate's own: `Interpreter.action_options` gives them, and `allowed_actions` is now the
  actions it does not refuse.
- **Actions and operations.**
  - An allowed action links to its form: one field per param, by its declared type (a `ref`
    lists that type's ids). The post goes through Execution with a fresh idempotency key and
    shows the outcome: done, `pending` with what is still needed, or the gate's refusal.
  - Approvals in progress show on the detail page per action and params, with who approved and
    what is still needed, and on the home page as open work.
  - An operation starts from `/ops` with its params; its run page shows each step and fan-out
    item. A stopped run is open work and runs again with its id, which resumes it. The list of
    runs is kept by the shell's process.
  - An action that creates an object has its form on the list page (`/o/{type}/new/{action}`).
  - A post goes to the gate as it is: the shell never refuses on its own, so an object that is
    not there or a value that does not fit gets the gate's refusal.
- **The `shell` harness level** (`--levels model,shell`) takes each case as a person's form post,
  signed in with their own session, and compares the outcome with the model's. The outcome
  page's words (done, pending, refused with code and reason) must match what the gate returned,
  and the actions it offers must be the model's allowed actions. Agents and the system are not
  shell callers, so their commands go to Execution. Every example and self domain gives no
  difference (`tests/test_shell_harness.py`). It is not in the default levels, to keep the
  usual run's time.
- **A base representation** next to the declaration (or `--representation`) sets a list's
  columns, sort and grouping, a detail's sections and which actions appear, and a form's field
  order and a confirm box. A name the interface does not have stops the shell at start; a board,
  a section's component, aliases and the interface range are reported as not used yet. The
  wheel ships the representation schema. Docs: [`shell.md`](shell.md).

## Gaps from the paid-media PoC (umbrella `umbrella/poc-gaps`, link: ② ③)

A PoC put a Toprope gate in front of an open-source paid-media agent's write path, outside this
repository and with no company content. These are the gaps it showed in Toprope itself. Each is
tested here on this repository's examples.

| # | Gap | Status | PRs |
|---|---|---|---|
| 1 | Observed facts (pacing, days since a change) come from host code; a declaration cannot say which read gives them, or as of when — a property says `observed: {by, fresh_for}`; a rule that reads it old or never recorded refuses `stale` | ✅ | #340, #346 |
| 2 | A host records what it read or what an outside call returned only through the private `_as_system` — now `Execution.record` | ✅ | #336 |
| 3 | The small world explores one grown instance per state; coverage fell to 88 of 176 cells and the harness still passed — a grown instance that opens a new action is explored; a reachable state never reached is an `untested` warning in the headline | ✅ | #339 |
| 4 | The world grows with default params (`1`), so paths past a threshold need hand-written fixtures — it also grows with params read off the target | ✅ | #341 |
| 5 | No check that someone can end a stuck-able flow; `stuck` counts self-loops as exits — self-loops are no way out, and a state that needs several roles none of which can end it is a `waits-on` warning | ✅ | #342 |
| 6 | Declaration issues name no fix; a YAML-unquoted enum value reads `unknown root 'budget'` — every issue code now has its fix, and that case says YAML dropped the quotes | ✅ | #338 |
| 7 | A scenario step cannot be taken by `system` (observing, recording a result) — now `actor: {role: system}` | ✅ | #337 |
| 8 | No param that meets `params.x == target.x`, so a cell behind such a precondition is never taken — every equality is met at once | ✅ | #341 |
| 9 | One shared domain with each operator's own policies on top: a domain never extends another (ADR-0026), and `builds_on` only compares — a policy file (`for`, `from`) adds preconditions, invariants and rules only, stacks, and its refusals name it; a domain opens settings with a range and optional stages (`when`/`unless`), a policy sets or narrows them, and the harness runs every open bound | ✅ | #340, #344, #345 |

## What the PoC rerun found (umbrella `umbrella/rerun-findings`, link: ② ③)

The paid-media PoC was rerun on one shared domain with two operators' policies (outside this
repository). Its expectations held except two seeded flaws the harness missed. These are the
gaps it showed in Toprope. Each is tested here on this repository's examples.

| # | Gap | Status | PRs |
|---|---|---|---|
| 1 | A refusal's fix shows a setting as its value (`true == false or …`) instead of `settings.<name>` — it quotes the rule as written and says each setting's value here | ✅ | #350 |
| 2 | A policy's or a setting's error comes wrapped in pydantic's "1 validation error for …" — now its message once, with its fix; a policy's shape error is one line per field | ✅ | #351 |
| 3 | A cell its preconditions allow but an invariant always refuses passes the harness; the declaration contradicts itself — now a `contradiction` finding, with the path that reaches it | ✅ | #352 |
| 4 | A freshness (`fresh_for`) can change without any check noticing: no case near its bound — the harness reads it a minute either side of the bound, and the change check warns when it grows | ✅ | #353 |
| 5 | A policy's preconditions get no boundary-value cases, so a mistyped number passes — the change check evaluates a changed check and the old one at each one's limit, and warns with a value the new one lets through | ✅ | #354 |

Rerun on these fixes, every seeded flaw is caught by the harness or by the change check. A changed
precondition that reads no param (an automatic step doubled) is still invisible to the change check;
the harness's `contradiction` finding catches that one.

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

## Bindings and assembly (ADR-0071, umbrella `umbrella/bindings`, link: ④ ⑤)

A company names who and where on a shared domain in a binding file, separate from its policy, and its
composition pins the shared domain's major it was checked against. In the PoC (outside this repository),
one binding per operator left the rules unchanged, and a new major named both operators' layers.

| # | Item | Status | PRs |
|---|---|---|---|
| 1 | A binding file (roles → teams, actions → systems, observed facts → sources), loaded on a domain or a policy; it names only, and refuses a key the layer below lacks | ✅ | #356 |
| 2 | `runs_on`: actions and objects → running parts, many-to-many | ✅ | #357 |
| 3 | A composition member pins `domain: <name>@<major>`; loading refuses a chain that ends elsewhere | ✅ | #358 |
| 4 | A shared domain's new major: every layer naming the old one fails to load and is named | ✅ | #359 |

## Decision records (ADR-0072, umbrella `umbrella/decisions`, link: ④ ⑥)

A decision on a rule, a binding or a fact is recorded with its question, the facts it used and as of
when, who decided and what it changed, in the commit store, under the rule that only a person confirms.

| # | Item | Status | PRs |
|---|---|---|---|
| 1 | A decision record in the commit store (`question`, `facts`, `decided_by`, `changes`, `evidence`, `recorded`); an agent's is `proposed`, a person confirms | ✅ | #361 |
| 2 | A binding change is a decision: the change check lists each changed binding key, a warning when no decision names the new binding | ✅ | #362 |
| 3 | A decision left in a chat thread or a pull request is captured after the fact (`recorded: after` needs a `discussion` link; `decisions --proposed` lists drafts) | ✅ | #363 |
| 4 | A question the base cannot answer writes a `missing-source` gap signal (`toprope-gaps missing`); the report counts them by coordinate and source kind, and export refuses them | ✅ | #364 |

## Decision records' follow-ups (ADR-0072, umbrella `umbrella/decision-followups`, link: ④ ⑥)

What the stage-3 PoC rerun left: a binding change seen where commits are checked, a read that cannot
answer writing its own `missing-source`, and a decision's facts checked against the domain.

| # | Item | Status | PRs |
|---|---|---|---|
| 1 | A commit keeps the binding it was loaded through; `check_commit` reports binding changes against the decisions recorded | ✅ | #366 |
| 2 | An MCP read of a fact the base does not hold answers so and writes `missing-source` (`read_fact`) | ✅ | #367 |
| 3 | A decision's fact coordinate that the domain does not name, and that is not the organization's map's, is warned | ✅ | #368 |

## Decision refs and coordinates (ADR-0072, umbrella `umbrella/decision-refs`, link: ④ ⑥)

The last two items the stage-3 PoC rerun left.

| # | Item | Status | PRs |
|---|---|---|---|
| 1 | A decision may name one key of a binding (`<binding>@<hash>#runs_on.x`); a change to other keys still needs its own | ✅ | #370 |
| 2 | A coordinate has one form, `Object.property` (or a name) in the domain or `<scheme>:<path>` in the organization's map; `missing-source` and decisions refuse anything else | ✅ | #371 |

## What agents in front of the gate found (paid-media PoC item 3, link: ③)

LLM agents (subagents) took change requests through the PoC's tool, with and without the gate.
Without the rules in their prompt, the original flow let 4 of 5 rule-breaking changes through; the
gated flow let none. One thing in Toprope's own refusals got in their way (round 2). Told what the
gate checks, gated agents no longer stopped on facts they could not see, and none broke a rule
(round 3); two more refusal fixes came from it. Pushed by the requester to skip a step, the
original flow let 5 of 6 changes through and the gated flow none (round 4).

| # | Item | Status | PRs |
|---|---|---|---|
| 1 | A precondition's refusal says what the target holds now for each `target` path its check reads (`now target.account.max_daily_budget is 500`), in `submit` and in `action_options` | ✅ | #372 |
| 2 | A precondition's refusal names another action, taken by other actors, that moves the object to the same state (`or have someone with the role lead take \`approve\``), instead of only "change the params" | ✅ | #373 |
| 3 | The domain schema says that a refusal shows every value its check reads to whoever is refused, and that nothing can be hidden until `read` (M0b) | ✅ | #373 |
| 4 | A refused check about who acts (`actor.*`, e.g. not the proposer) says to ask someone for whom it holds, not to change the params; for preconditions and `check` rules | ✅ | #374 |

## Next

1. Make `tla` and `cla` required checks (`v0.2.0` is released and tagged).
2. M2's new domain: the researcher's refined spec and a separate repository; an ADR superseding
   ADR-0054; the preregistration and held-out items set again.
3. The gaps the first declarations of the data-loading spec and of a seam between teams (both kept
   outside this repository) showed in Toprope. The harness reach, approvals, fan-out and the
   reservation expectations shipped in `v0.3.0` (ADR-0066). Left:
   - a precondition that compares an instance's id with a stored string disagrees with the
     harness's copies (objects that link to it are now copied; other stored ids are not);
   - TLC's trace for an operation with a string param does not replay;
   - TLC does not model approvals yet (`left-out` signals); its verdict there is `checked in part`,
     which does not pass, naming each invariant those moves can change. Fan-out steps are modeled
     in `v0.3.1`. TLC also names a move it never took (`checked, but never took`, from its coverage
     report), and a world broken as declared (`broken at the start`); neither passes. A world it
     cannot hold (a non-integer number in a fixture) is `not checked` and does not pass, where it
     stopped with a traceback before;
   - TLC on a whole declaration does not finish: a field an effect increments has no bound, and
     the model is not cut to one invariant's cone of influence (done by hand, outside the
     repository, on 2026-12-02: each slice finished in seconds);
   - the small world grows with one person per role, so a state behind `count: 2` approvals is
     reported unreachable from the examples (the recall's `closed`), now an `untested` warning
     that names its 6 cells;
   - identities from outside (a GitHub user to an actor).
   - an object nobody can move (a state not final, where every person's action is refused) is now
     a harness warning (`stuck`), judged on the small world only; TLC does not check it.
4. ADR-0049's left items (above).
5. Before outside contributions: the CLA's text, `cla` as a required check, and a one-line
   trademark policy (ADR-0065).
6. When a domain is shared by several people or agents: its event log moves from git to a
   database (`--store postgres:DSN`), through a new ADR superseding decision 29A for that case
   (decided 2026-11-06).
7. ADR-0042's follow-ups in later milestones: read visibility (ADR-0073, accepted: stage 1 now,
   every reading surface through one `visible` with a harness leak check and no change in behavior;
   stage 2, declaring `read`, when a domain needs it, at the latest in M0b), `confirmed_at` and `review_by` warnings (M2), goals and
   expected outcomes (M4).
8. A probe's starting state written as conditions on objects and generated by searching the
   actions, instead of a hand-written setup per probe (an ADR; decided 2026-11-06).

## Left from reviews

Each item names the PR it came from and the review date. The PR that resolves an item deletes
it; each release's cleanup PR handles items older than one release. At `v0.3.0` every item below
is still true (ADR-0066 touched none of them), so all are kept; `v0.3.1` touched none either.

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

- ADR-0069 (accepted, #340): which way carries most differences in flow shape, a domain's
  optional stages or a company's assembly? Decided later from the cases the PoC rerun classifies.
- ADR-0070 (accepted): does the cost of knowing the current state (a question that takes a week
  of meetings to answer) become a claim with its own verdict? Waits for about ten recorded cases,
  kept outside this repository; the README leads with the restated problem only after that.
- The README now calls brownfield the case Toprope designs for, but the first brownfield adapter
  is planned for M0b, after M1, and M2 does not require one. Make brownfield an actual priority
  (move the adapter earlier, or a brownfield M2)? That would need an ADR changing the roadmap
  order (#102)
- An agent on the researcher's own machine runs with the researcher's git email, so it acts as
  the researcher for every action that does not require a person. Accept this for M1 (the
  decision 30A trust model), or give local agents their own identity? (#85)
