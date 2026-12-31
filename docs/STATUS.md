# Status

Link: none (enabler). A snapshot of what is done and what is left, and nothing else. History
lives in git, the PRs and the ADRs (`git log -- docs/STATUS.md` shows which PR last changed
this page); plans live in [`roadmap.md`](roadmap.md) and the milestone and experiment docs.
Every PR into `develop` or an `umbrella/*` branch fixes any line here it makes untrue, or says
why not; each release trims it ([`AGENTS.md`](../AGENTS.md), "Progress").

Updated: 2026-12-31 · Cleaned for release: `v0.6.0`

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

## Since `v0.6.0`

- **TLC on limits over a total** (ADR-0077 §5): rules over two links and `referrers('LINK', OBJECT)` are modeled, and a test compares what
  TLC and the interpreter compute on random expressions. Older faults where TLC said "checked" over a break are fixed: a value set on a
  new object was ignored; a param that only another object's rule, a `check` rule or an operation reads was tried with one value; a `ref`
  never named an object the model made; a left-out move that a modeled guard depends on did not make the check partial; null
  reservation keys, and those of objects not recorded, counted as keys; a reservation was asked with the key from before the step; a param
  that sets the stage was tried with one value.
- **TLC on optional params**: each is tried left out and given, in actions, creation and operations, so a break that needs one is found. A link
  that names an object of another type leads nowhere, as in the interpreter. TLC no longer tells states apart by the last move, which cuts
  the self domains' states (Authoring 3,185 → 176). A run stops after 10 minutes (`not checked`), which an action with four or more optional
  params that something reads can reach (#412).
- **The harness on correct declarations**: it no longer stops, or reports a fault, where a rule or an actor's `where` reads a param, a rule or a
  reservation refuses a creation, approvals meet a reservation, an effect sets the stage or the key, a check leads back to objects of its own
  type, or a sum counts an object the harness made. Such a declaration, and one whose reservation has a capacity, runs each case in a world of its
  own; with a capacity, the MCP level takes three to six times as long. Each capacity is tried with one place left and with none.
- **A claim of an example listed before the object its key goes through** was not made, so a gate started from such examples let one more in.
  A store written before this is not repaired.
- **A break TLC finds is one the harness finds too**: where its first search finds none, a second one tries the values TLC tries, also with an
  optional param left out, and lets each creating action make one object (13 of the seeded breaks were `harness gap` before). It stops after 5
  moves or 4,000 commands and says so (`exploration.wider`), and adds one to three seconds. A trace of TLC's that ends where the gate's guard
  stops an operation's step, a reaction or a timer is replayed, and the explorer takes a kept list in its own order (#416).
- **TLC checks one invariant at a time where the whole is too large**: each on the part of the declaration it depends on, so a counter or an
  unrelated object no longer makes the declaration `not checked`. What no invariant depends on is named, not followed. A declaration that
  can be split has 5 minutes for the whole and 5 for its parts, where the whole had 10 (#417).
- **TLC counts approvals** (ADR-0066 §2): who approved which call, reset by any step on the object, with as many people of a role as an
  approval needs. `examples/recall` is `checked`, where it was `checked in part`. Only one call waits per object at a time, which reaches
  the same states. The harness's wider search has those people too, and the explorer drops approvals on an action that changes nothing.
  An approval already given stands when its person could no longer give it, as at the gate: the explorer dropped it and missed such a break (#417).
- **A refusal that another command overtook** is decided again. A check that leads back to its own object could read it after the other command,
  and the answer then showed the state from before. It was refused, never wrongly allowed, but the harness reported a `race`.
- **A fan-out over an object that is not recorded** (ADR-0078): an operation's step used to leave it out and end `ok`. It is now refused before
  its first item, names what is missing, and the same run goes on once that is recorded. The explorer and TLC take it so, and say when the
  examples stop a step this way. A reaction notes that it did not reach one (`ReactionUnreached`).

## Shipped in `v0.6.0`

- **A rule can limit a total** (ADR-0077, #404–#408): `sum()`, over a list or over `referrers('LINK', OBJECT)`. With `before_sums: true` the proxy
  reads the other objects before the call, and it records links the server's answers name. `count`, `any` and `all` refuse over an object that is not
  recorded. Measured with agents under one limit ([results](experiments/gate-sum-results.md)): the gate held it in 80 of 80 runs, a prompt that says to read
  the list before each raise in 73, and one with the rule only in 39.
- **Many calls in one request** (ADR-0075, #398): `batch: true`. With the rules only in the gate, bulk changes cost 52% less than with a prompt alone (large
  model; small: 29%).
- **One question over a server's whole list** (ADR-0076, #401): `query: true`. It costs 62% less than reading the list (small model: 57%). `--sync` reads every page.
- **A call that got no answer is read back by the proxy itself** (#395).
- **What the gate costs and saves is measured** (#394, #396, #399, #402; [results](experiments/gate-cost-results.md)): with the rules in the prompt too, about
  2% more dollars, and no broken rule.

## Shipped in `v0.5.0`

- **Runs that outlast the wait** (ADR-0074 stage 2, #389, #391): a screen's executor says whether a run ended
  (`run_status`). The store is let go while the upstream works, each object is held until its call ends, and
  a binding may say `parallel: true`. Docs: [`examples/proxy`](../examples/proxy/README.md).
- **A limit over several objects counts calls that are not settled** (#390). ADR-0074 §2 names three kinds
  of limit this does not cover.

## Shipped in `v0.4.0`

One line per area; the PRs, ADRs and docs hold the detail.

- **The shell's first slice** (ADR-0068, #325, #326): `toprope-shell` serves a declaration as plain HTML
  over the gate (sign-in, lists, detail with each action allowed or refused, forms, approvals,
  operation runs, a base representation), and a `shell` harness level. Docs: [`shell.md`](shell.md).
- **Gaps the paid-media PoC showed** (#335, #332–#334): observed facts with `fresh_for` and `stale` refusals,
  `Execution.record`, `system` scenario steps, a fix for every declaration issue, the harness
  exploring more instances and params read off the target, `untested` and `waits-on` warnings.
- **Each operator's policy on one shared domain** (ADR-0069, #340, #344–#346): policy files that only
  narrow, settings with ranges and optional stages, the harness at every open bound.
- **What the PoC rerun found** (#349): refusals quote settings as written, policy errors once with
  their fix, `contradiction` findings, observed bounds and widened preconditions in the change check.
- **Bindings and assembly** (ADR-0071, #355): binding files, `runs_on`, compositions pinning a shared
  domain's major.
- **Decision records** (ADR-0072, #360, #365, #369): decisions with their question, facts and who
  decided, in the commit store; binding changes as decisions; `missing-source` gap signals and
  `read_fact`; one form for coordinates.
- **Refusals an agent can act on** (#372–#374, from the PoC's item 3, LLM agents in front of the
  gate): a precondition's refusal says the target's current values, names another action that
  reaches the same state, and says to ask someone else when the check is about who acts.
- **Read visibility, stage 1** (ADR-0073, #376, #377–#382 in #378): every surface that shows a caller
  an object, its history, a fact, its actions, a refusal or an outcome reads it through one
  `visible`; a hidden value is named as hidden in a refusal, with the check still quoted; the
  harness's leak check (`toprope.harness.leaks`) seeds a hidden value and reads every surface as each
  role that may not read it. The declaration cannot say `read` yet (stage 2), so nothing is hidden;
  tests hide a property through `Execution.may_read`.
- **Upstream calls that survive a crash, and systems with no API** (ADR-0074 stage 1, #384–#386):
  `toprope-proxy` records a call before sending it, holds an object whose last call is unsettled, and
  takes every caller (timers, reactions and operations too) through the same checks. With
  `screen: true` it settles a call only by reading the object back. No executor is shipped. Docs:
  [`examples/proxy`](../examples/proxy/README.md).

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
| **M2's domain.** ADR-0067 (accepted): M2 runs on the domain package the researcher builds at work, kept outside this repository; the data-loading domain becomes a second domain. ② is judged by people in the company (a labelled Q&A evaluation); seeds are change requests on the overlay and the package's data; the UI is Toprope's, generated from the declaration. Next: the roadmap and the M2 design rewritten, ADR-0068 for the UI's first slice (accepted; shipped in `v0.4.0`), then the researcher's preregistration | ✅ | #324 |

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

**The order of the tool's own work** (2026-12-29): first what says "no problem" over a problem, then what reports a problem that is not there,
then what checks more. (a) `v0.7.0`; (b) the proxy's items under *Left from reviews*. The rest waits on the researcher (1, 2, 4, 5)
or on a domain that needs it (6 to 9).

1. Make `tla` and `cla` required checks (`v0.2.0` is released and tagged).
2. M2's new domain: the researcher's refined spec and a separate repository; an ADR superseding
   ADR-0054; the preregistration and held-out items set again.
3. The gaps the first declarations of the data-loading spec and of a seam between teams (both kept
   outside this repository) showed in Toprope. The harness reach, approvals, fan-out and the
   reservation expectations shipped in `v0.3.0` (ADR-0066). Left:
   - a precondition that compares an instance's id with a stored string disagrees with the
     harness's copies (objects that link to it are now copied; other stored ids are not);
   - a step of an operation, a reaction or a timer that takes an action with approvals is left out of TLC's model; its verdict there is
     `checked in part`, which does not pass, naming each invariant those moves can change;
   - a field an effect increments has no bound: TLC now finishes on every invariant that does not depend on it, and not on one that does;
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
7. ADR-0042's follow-ups in later milestones: read visibility stage 2 (ADR-0073: loading accepts
   `read`, and the harness runs the leak check on a domain that declares it; when a domain needs
   it, at the latest in M0b), `confirmed_at` and `review_by` warnings (M2), goals and
   expected outcomes (M4).
8. A probe's starting state written as conditions on objects and generated by searching the
   actions, instead of a hand-written setup per probe (an ADR; decided 2026-11-06).
9. ADR-0074, systems without an API: stages 1 and 2 are shipped, tried only against a simulated console.
   Stages 3 and 4 (an example executor, a person as the executor) wait for a domain that has such a
   system.
10. The harness and TLC compared on breaks that take many steps: the harness's wider search stops at 5 moves or 4,000 commands.

## Left from reviews

Each item names the PR it came from and the review date. The PR that resolves an item deletes
it; each release's cleanup PR handles items older than one release. At `v0.6.0` every item below
is still true and kept: the proxy's changes since `v0.5.0` touched none of what the older items name, and each waits on M0b, an ADR
or later work.

- From the reviews of approvals and one invariant at a time in TLC (#417, 2026-12-31): under an invariant with `within`, an approval that the gate's
  guard refuses counts as a move, in TLC and in the harness's wider search alike, so a break there can be one move early.
- **An invariant that leads back to its own object** (found 2026-12-29 by the review of the harness's expectations): for
  `sum(target.store.products, p, p.stock) <= 12` the gate reads the object as it was before the step, so it lets the step break the invariant.
  The harness now finds it. Writing the others and the object apart (`p.id != target.id`, `+ target.stock`) works.
- **The change check runs the first search alone** (review 2026-12-31): a break only the harness's wider search or TLC finds is not seen there
  unless TLC is configured.
- **A list written out with a link to one** (review 2026-12-30): `for_each: "[target.main]"` where that object is not recorded is refused without
  naming it.
- **A run that a refusal stopped does not go on** (found 2026-12-30 with ADR-0078): the refused step's outcome is stored under its key, so the
  same `run_id` is refused again after the reason is gone, and a new run may be refused at a step already done. Nothing warns of it.
- **ADR-0076's code** (review 2026-12-29): the question tool's description and example name every declared property, also one a
  role may not read. It cannot happen until `read` can be declared (ADR-0073); fix it together with that.
- Examples (`world.fixtures`) carry no provenance in schema v1, so an example an agent adds from an answer is never confirmed by a person; the answer log keeps it. A schema change (provenance on fixtures, and the review listing them) needs an ADR (#220, 2026-11-10)
- `toprope-proxy` (#240, review 2026-11-10): a binding's confirmation is a record in the binding file
  (who, when, the hash of what it binds), so it fails on any change, but an agent that can write
  the file can also write a record; a signature, or the record in a log only a person's action
  appends to, would close that. Until then the binding is kept where agents cannot write.
- The `rules` extractor (#228, review 2026-11-10) reads only sentences with a binding word:
  imperatives without one ("Keep PRs small") are missed, and some descriptive sentences ("these
  cannot be enforced") become questions. A sentence parser, or a model behind the same port, could
  do better; the interview covers the gap until then.
- `<tool>_batch` (ADR-0075, review 2026-12-29): a call recorded but not sent, because the proxy died between, is taken for one asked
  before, so a request that sends it and gets no answer goes on to the next. Nothing is sent twice.
- `toprope-proxy` (#395, review 2026-12-28): a call set off beside a reaction that called upstream first, or an
  action's second call, has no record of its object before it, so a person decides when `--resolve` cannot. A tick on
  a server that hangs waits 10 seconds for each open call.
- `toprope-proxy` (#391, review 2026-12-27), so before it too: without `settle_after` in the binding, a server still working
  on a call whose proxy died or stopped waiting may be read too early by `--resolve`, which then records "did
  not happen" (ADR-0074, Consequences).
- `toprope-proxy` (#390, review 2026-12-26): it does not start when a bound action has an actor rule with
  `where` (`offered_to_agents` puts it in a set). A decision that lists `referrers()` which a reply can
  add to reads every object of that type and its calls, about 0.4 s at 3,000 objects; an index would fix it.
- `toprope-proxy` (#385, review 2026-12-23), all so before it:
  - a process killed between claiming a command's key and storing its outcome (no server is called in
    between) leaves the key "still running" for ever. If `EffectRequested` was written, `--resolve`
    settles its call (#390). A reaction stopped there is lost;
  - after an upgrade, a call that an older proxy died in looks like one never sent, so the same key
    sends it. `--resolve` takes it as unknown (#390). The release note should say to run it first.
- `toprope-proxy` (#230, review 2026-11-10): an upstream reached by URL (streamable HTTP) is not
  tested yet. Upstream tools are registered in one process-wide table, so `validate_domain` in a
  process that runs a proxy also knows them. The proxy serves over stdio only, with a static
  identity map (M0b brings HTTP serving and identity providers).
- The Ossie extractor (#226, review 2026-11-10) takes a stage field's first enum value as `initial`
  and keeps a stage field optional if the source does; the interview asks which stage comes first,
  but the draft does not mark the guess. Auto Ontology's certification does not reach the draft
  (its Ossie export drops it; a reader for its REST API could carry it).
- **Not from a review (gate-cost, 2026-12-27)**: outside `screen: true`, `read_back` cannot compare with
  `before`, so a call that changes a value by an amount can only be read back if the server shows its last change.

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
