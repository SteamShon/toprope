# Status

Link: none (enabler). A snapshot of what is done and what is left, and nothing else. History
lives in git, the PRs and the ADRs (`git log -- docs/STATUS.md` shows which PR last changed
this page); plans live in [`roadmap.md`](roadmap.md) and the milestone and experiment docs.
Every PR into `develop` or an `umbrella/*` branch fixes any line here it makes untrue, or says
why not; each release trims it ([`AGENTS.md`](../AGENTS.md), "Progress").

Updated: 2026-12-01

Legend: ✅ done · 🟡 in part · ⬜ not started

## Summary

| Milestone | Link | Status | Note |
|---|---|---|---|
| M0a thin slice | none (enabler) | ✅ | released as `v0.1.0` (#65); the tag is not pushed yet |
| M1 self-compile | ① ⑥ pilot, no verdict | ✅ | closed after the recheck ([`M1-report.md`](experiments/M1-report.md)): Toprope with its LLM review leads on recall (first run 0.84 against 0.64 NL; recheck 0.94–1.0 against 0.44–0.62, biased and a reference only); the grader's noise (0.18) moves to M2's grader redesign; six probes carried to M2's probe design; ⑥ inconclusive. Its raw run records are kept in git history, out of the tree (ADR-0055, #265; `tools/run_archive.py restore`); `phase-b-recheck-combined/` stays whole until M2's grader is frozen |
| U usability before M2 (ADR-0049) | none (enabler) | 🟡 | the four themes' code is in `develop` (#201, #213, #218, #224); F1 baseline recorded; the targets are not measured yet. Left: F2 on ADR-0053's path, run by a newcomer the researcher finds; F1 measured again from theme 1's merge; ADR-0051 §4–5 (a Sources domain), proposed, for the researcher |
| M0b surfaces and effects | none (enabler) | ⬜ | |
| M2 dogfood | ③, ① provisional, ② observed | 🟡 | the researcher's own paper trading of US stocks (Alpaca), every role the researcher's (ADR-0054): the first ③ verdict; ① a provisional result (the table stays `untested`); ② only observed. Spec decided ([`M2-spec.md`](experiments/M2-spec.md), #262), not frozen. **The researcher has since moved M2 to a data-mart management domain run with a partner (2026-12-01); its ADR and spec are not on `develop` yet, so this row and ADR-0054 still describe the earlier plan** |
| M3 shared language | ④ | ⬜ | |
| M4 evolution | ⑤ | ⬜ | |
| M5 handoff and release | ⑥ (partial) | ⬜ | |

No link has a verdict yet: every row of the README
[claim-status table](../README.md#claim-status) is `untested`.

## M0a thin slice

✅ Released in #65 (umbrella #15): declarations and semantics, model interpreter, Execution and
event stores, `toprope-server` MCP, authoring MCP, world map, harness, change check with log
replay and in-flight check, incremental analysis, commits and branches (ADR-0029, ADR-0033).

## M1 self-compile

| Item | Status | PR |
|---|---|---|
| Probe suite (P01–P08) and verdict rules, frozen (`experiments/m1/instruments/FROZEN.json`) | ✅ | #56–#58, #61 |
| Change requests (20) and the sealed change key (options drafted on request and selected by the researcher, ADR-0034), frozen | ✅ | #92 |
| Binding (intent → element names; drafted on request, ADR-0038), frozen | ✅ | #93, #94 |
| Phase B run protocol (drafted on request, decided by the researcher), frozen | ✅ | #123, #133 |
| Phase A: the Authoring and Delivery self domains, built and confirmed | ✅ | #69, #73, #74 |
| First self-domain commits approved | ✅ | #77 |
| Domain guide at preview | ✅ | #67 |
| Mechanical harness layer (ADR-0035) | ✅ | #71 |
| Domain commit store kept in git | ✅ | #75 |
| Generated `toprope-run` and how-to-work guide (ADR-0036) | ✅ | #76 |
| Switch-over (ADR-0037, umbrella #81): only the kernel stays hand-built | ✅ | #81 |
| Phase B: the change sequence on the three arms (umbrella `umbrella/m1-phase-b`) | ✅ | #99 |
| M1 report ([`experiments/M1-report.md`](experiments/M1-report.md)) | ✅ | |

### Switch-over (umbrella #81)

| Sub-PR | Status | PR |
|---|---|---|
| 1. Workspace into the kernel; interview operations as kernel services | ✅ | #80 |
| 2. Per-domain layout and a JSONL event store in git; Authoring calls the interview services | ✅ | #82, #83 |
| 3. `toprope-run` as yourself from your git identity (`toprope.identity.yaml`) | ✅ | #85 |
| 4. The whole loop on the generated tools, end to end; the regeneration check passes | ✅ | #86 |
| 5. Remove `toprope-author`, `toprope-deploy` and their hand-written guides; merge, checkout and confirm-all declared; the kernel's command reference generated (`docs/kernel-commands.md`) | ✅ | #89 |
| Researcher sign-off; the umbrella merges into `develop` | ✅ | #81 |

Signed off by the researcher and merged into `develop` (#81). Nothing but the kernel is
hand-built: the self domains run from their declarations, and their guides and the kernel's
command reference are generated.

### Phase B (umbrella `umbrella/m1-phase-b`)

| Sub-PR | Status | PR |
|---|---|---|
| 1. Execution protocol (ADR-0040); amended in 2a to run on the researcher's own Claude Code, on their machine | ✅ | #98 |
| 2a. Harness core: each role a fresh `claude -p` with only the harness's confined tools; stop at the usage limit and resume; progress line; the NL and structured-spec arms; the NL skill's rendering. Tested with a fake model and a fake `claude` | ✅ | #100 |
| 2b. The Toprope arm: a sandbox with fixed tools, the compiler's checks and a preview, the stand-in for person-only steps and its override of a failed check (the floors still hold). Tested on the real kernel | ✅ | #101 |
| 2c. The probes: eight starting states built once per run with the approved tools (a small `library` domain), the same generic tools in every arm, the deployed domains' generated MCP in the Toprope arm; the probe agent never sees what a probe checks | ✅ | #103 |
| 3. The three arms' materials (`experiments/m1/arms/`): structured and Toprope built from the approved commits, the NL skill rendered blind; reviewed side by side by the researcher | ✅ | #105, #163, #166 |
| 4. Scorer (`grade` proposes labels with a grader, `score` computes the metrics and pilot verdicts from the researcher's confirmed labels; the key opens only here and only after every arm ran every change), tested with a synthetic key; the probes now also run once before any change | ✅ | #106, #164 |
| 5. Dry run (changes 1–2), run by the researcher: time and usage per change | ✅ | #109 |
| 6. Full run, scoring confirmed by the researcher, M1 report. The first full run (#112) is superseded (`experiments/m1/runs/superseded/`): it ran before the run protocol was frozen, and from `authoring@4` | ✅ | #112, #166, #170 |
| 7. Re-baseline on `authoring@9` + `delivery@1` (researcher's decision, 2026-11-07): today's harness finds an invariant break in `authoring@4`, so the deploy floor refuses it. The harness reads the baseline from fixed repository revisions, never the working tree; materials rebuilt; the binding's `domain_version` amended; the NL skill removed until the researcher renders it again (the NL arm refuses a stale one); the editor is told when the kernel refuses its proposal | ✅ | #163 |
| 8a. No experiment words (protocol §1): the harness's prompts, the change requests and probe requests as given, tool names and descriptions, and workspace file names are checked, and a run stops before showing one; tools never show the workspace's absolute path. The decision log (§4): `runs/phase-b-runs.tsv`, append-only, one row per edit, review or check, deploy and probe, with a pointer to its evidence; a change run again is superseded by a new row | ✅ | #164 |
| 8b. Repeats and spread (protocol §2–3): five reviews and three probe runs per change; the Toprope arm's checks once, again uncached on three changes, and five timed repeats with the part that bounds each; every arm's flags graded in one pass per change under random labels A, B, C (the mapping kept apart), the script's and the grader's labels both kept; recall and precision per run with mean, minimum and maximum; the noise floor, marked next to the rule a gap affects. The agents' prompts are frozen with the protocol (§1): their hash goes in `FROZEN.json` through `python -m phase_b freeze-prompts` (the researcher's step; a change needs `--reason` and keeps the old hash), and a run refuses until then | ✅ | #164 |
| 9. How Phase B runs now (ADR-0047, superseding ADR-0040 §2): a Remote Control session on the researcher's computer runs the harness from `phase_b/RUNBOOK.md`, never opening the key, the binding or the blind labels; the researcher keeps three judgments; `to-decide` lists only the grades that need one | ✅ | #165 |
| 10. What an older run leaves behind is not a run: `worlds/` counts as built only when every probe's starting state is in it, and a Toprope sandbox only once the materials are; caches git ignores (left by `git mv` of the first run) are kept aside, and the harness builds afresh. Found by the first dry run on the researcher's computer (2026-11-08), which stopped at once on all three arms | ✅ | #167 |
| 11. The Toprope arm's tools stay fixed: its stand-in and editor run the toolchain's files (`--working-copy`). Since ADR-0045 a member runs its deployed commit, and the sandbox's commit stores are the arm's, so the arm's own deployed changes had become its tools; change 9 (a request field the handoff does not send) then left the composition unable to compile and stopped the arm at change 10 (2026-11-08). The Toprope arm's changes 1–9 ran on drifting tools and run again | ✅ | #168 |
| 12. The run's first two steps (RUNBOOK 1–2): the agents' prompts frozen at the researcher's instruction (2026-11-08); the NL skill rendered again from `authoring@9` + `delivery@1` and accepted by the researcher side by side with the declarations (2026-11-08) | ✅ | #166 |
| 13. The run (RUNBOOK 3–6): dry run, full run (20 of 20 on each arm), grades confirmed by the researcher (the three probe runs `to-decide` listed, 2026-11-08), score (`runs/phase-b/scoring/metrics.json`) | ✅ | #166 |
| 14. The Toprope arm's flags on the kernel's inputs: the first scored run (#166) took them by checking each commit again on the deploy environment's events, which are empty, so every log replay finding was lost (the kernel's own check replays the member's history, ADR-0045). Flags now come from the recorded base and the member's own history, and each says whether its base had it (`carried`); `phase_b recheck-toprope` takes them again from the stored commits (nothing is run by a model), keeping the first under `check.original`; then `grade` and `score` run again | ✅ | #169, #170 |
| 15. The Toprope arm with its LLM review (the researcher: the fair comparison is Toprope's declarations, scenarios, compiler and LLM together against the NL skill with an LLM, 2026-11-08): `phase_b combine-toprope` reviews the Toprope arm's own edits five times with the frozen review prompt and adds the compiler's flags, into `runs/phase-b-combined` for `grade` and `score`; an arm added after the first scoring, reported as such. Also a secondary precision that counts a compiler check once per change and leaves out what the base had | ✅ | #172, #173 |
| 16. The grader is asked once more for JSON when it answers in prose (M1 lost six verdicts that way, decided by the researcher); a gap equal to the noise floor is not "within" it (both rounded) | 🟡 | |

How a run works (ADR-0047): the researcher opens a session through Remote Control on the
repository's folder on their computer, and it follows [`phase_b/RUNBOOK.md`](../experiments/m1/phase_b/RUNBOOK.md):
it runs the harness, pushes the results and stops for the researcher's three judgments (the
prompts, the NL skill, the grades `to-decide` lists). Each role is still a fresh, tool-confined
`claude -p` the harness starts; a stopped run continues with the same command.

### How the self domains run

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

## Lessons from pstack (umbrella #121, link: ① ② ③ and none)

Six changes taken from a review of the pstack agent skills (`cursor/plugins`), one sub-PR
each into `umbrella/pstack-lessons`. Each sub-PR changes only its own item below.

- ✅ 1. Rules enforced by checks, not text: a `checks` workflow runs the tests and
  `instruments.py verify --run`; a workspace source that matches no file is reported
  (`Workspace.stale_sources`, the mistake #91 fixed); `AGENTS.md` pairs each rule with what
  enforces it. Three rules stay text only (gold sets, real tests, model identifiers): no past
  mistake to prove a check on (#122)

- ✅ 2. M1 Phase B run protocol (`experiments/m1/instruments/run-protocol.md`): blinding, grading
  by sanitized label, reviewers 5 runs and probes 3, the spread with every number, run records
  in git. Drafted (#123); its four questions decided by the researcher on 2026-11-07, and frozen
  by hash (`freeze-protocol`; `verify --run` needs it) (#133)

- ✅ 3. Commits cite evidence that must resolve, with how strong it is (ADR-0041, Resolved 3, with
  a dated note). The kernel's `cite_evidence` refuses a ref that does not resolve (an interview
  line, a source chunk, a check recorded on the commit, a stored event, or an approval run the
  `human-request` workflow recorded in `.toprope/approval-runs.jsonl`) and records its strength
  (pointed, ran, observed or approved); `toprope-commits evidence` lists it. One mechanism: the
  `commit` service no longer takes free-string evidence. Authoring calls `cite_evidence` and
  `commit_draft` dropped `evidence`, through the loop from develop's `main`: proposed by the
  agent, confirmed, approved, deployed and verified by the researcher (Authoring `main` is
  `7-92bcb1c921be21bd`) (#124)

- ✅ 4. World map state charts show where the harness found a break: failed arrows, `breaks`,
  `mayBreak` and `unreachable` states, arrow conditions in brackets, and each minimal flow told
  step by step (`minimal-flows.md`; `docs/world-map.md`). A TLA+ export checked by TLC, as a
  second oracle beside bounded exploration: ADR-0043, umbrella #135 (#125)

- ✅ 5. Harness mutants (`toprope-harness --mutants`, `docs/harness.md`): each seeded break given to
  the execution level must be caught. Three survived in the examples (paid-media's `step-limit`
  and `not-the-proposer`, refunds' `within-window`), so precondition tests now make a boundary
  instance when the world has none, including for preconditions that read `params`. Every
  mutant of the examples and both self domains is caught (Authoring 61, Delivery 29) (#126)

- ✅ 6. The self domains' logs advance on one line: `AGENTS.md` says two branches never run the
  loop at the same time, and the `checks` workflow fails a PR whose head does not extend each of
  the base's append-only logs (`tools/logs_check.py`; it catches #124's first, diverged run)
  (#129)

## TLA+ cross-check (umbrella #135, link: ③)

The harness checks a declaration by bounded exploration. ADR-0043 adds a second, exhaustive
oracle: the declaration exported to TLA+ and model-checked by TLC in CI, each counterexample
replayed on the interpreter. One sub-PR each into `umbrella/tla-cross-check`; each changes
only its own item below.

- ✅ 1. ADR-0043 (accepted): one declaration's model level; TLC in a pinned `tla` CI job; each
  counterexample replayed on the interpreter, a harness gap or a model mismatch fails; actions
  using time, links or creation left out and reported; every example and both self domains under
  a 1,000,000-state bound (#136)

- ✅ 2. Exporter (`toprope.tla`; `toprope-harness --tla DIR`): a declaration's model level as a
  TLA+ module and TLC config, values tagged so the check language stays fail closed; actions that
  create objects, use time or follow links are left out and named (#137)

- ✅ 3. A `tla` CI job (`.github/workflows/tla.yml`, `tools/tla_check.py`): TLC 1.8.0 pinned by
  sha256. The four examples are checked (paid-media 133,686 states, no break), and a seeded break
  (paid-media without `not-a-holdout`) must be found, so the job can fail; a model TLC cannot
  check, or a reached state bound, fails (#137)

- ✅ 4. Replay (`toprope.tla.replay`): each TLC counterexample is read from TLC's trace and taken
  again on the model level; a break the harness also reports is `known`, one it missed a `harness
  gap`, one the interpreter does not reproduce a `model mismatch`; the last two fail the `tla` job,
  and the seeded break must be found and reproduced (#138)

- ✅ 5. Every example and both self domains in the `tla` job, each fixture checked alone (the
  modeled instances are independent). TLC first found a **harness gap** in each self domain (a
  late kernel reply with a failing result on an approved commit, or on a deployed request); both
  declarations now refuse those replies (item 6), and the harness finds the one-step kind itself
  (item 7) (#139)

- ✅ 6. The self domains refuse the late kernel replies TLC found: Authoring's `record_check` on an
  approved commit (`settled`), and Delivery's `preview` of a deployed request (`not-deployed`; a
  refused deploy can still be retried). Through the loop: proposed by the agent, confirmed,
  approved, deployed and verified by the researcher (Authoring `main` `9-b4ec65433222f096`,
  Delivery `main` `4-3e90586c40faf7d7`) (#140)

- ✅ 7. Param tests: each allowed cell, on every instance in its state, with one finite param (boolean,
  enum, integer) set to each other value; the harness now finds the Authoring break by itself.
  A break that first needs a state the small world never builds (Delivery's) stays TLC's;
  `docs/harness.md`, "What each one catches" (#141)

## Review follow-ups (umbrella #143, link: ① ③)

From an integrated review of #135 (2026-11-07): the mechanical guarantee had gaps the self-compile
showed, and the loop is heavy even for experts. One sub-PR each into `umbrella/review-follow-ups`;
each changes only its own item below. Not here: a confirmation view for non-developers (needs
M0b's UI), checking the non-developer claim (M1 Phase B, M2), TLC modeling creation and links
(Next).

- ✅ 1. A late kernel reply is recorded, not applied (#148)
  Narrowed from "only for a call that is waiting for it": the review's gaps were late replies.
  A reply whose object someone other than the kernel moved out of its called-in state is
  refused with `late-reply`, its result kept in the outbox record.

- ✅ 2. The change check replays past actions from the domain's own event log in git (#144)
  `toprope-run`/`toprope-server` with `--composition` give the kernel each member's store, so
  `change_check` replays a self domain's real history with nothing deployed. Only actions this
  change newly blocks are errors; the base's own blocks are counted. On Authoring's log: 96 of 96
  re-decided, 0 blocked, 2 blocked by the base too (the `commit_draft` calls with `evidence`
  from before #124).

- ✅ 3. Breaks that need several steps are caught before approval, not only in CI (#145, ADR-0044)
  With `TOPROPE_TLC_JAR`, the change check runs TLC (`tla` check) and the kernel approves only a
  commit whose `tla` check passed. The human-request workflow installs the pinned TLC; a request
  runs `check_commit` before `approve_commit`.

- ✅ 4. One change, one request: confirm, commit, check and approve in one declared step (#146)
  A request step's target may be `$commit`: the commit an earlier `commit_draft` step of the same
  request made, read from its output. `human_request.py change` writes the four steps. A request
  is tooling, not a declared action: the steps stay the Authoring declaration's own.

- ✅ 5. `verify` runs the domain's probes instead of taking a checkbox (#147)
  The kernel's `probe` service checks a deployed commit in use: its build and the floor, its
  scenarios at the execution level, and every object in the deployed store against every
  invariant (`check.in_use`); recorded as the `probes` check. Delivery's change is proposed
  (`run_probes`, `record_probes`, `verify` needs `probes-passed`, a new deploy clears probes);
  The researcher confirmed, approved, deployed and verified it in one human request (approval run
  42349530977): Delivery main `5-35b215f4a8901224`, its `tla` check passed in the approval
  (ADR-0044, 8492 states), its probes passed.
  A proposal inside an element (`actions.verify.effects`) now proposes the element again.
  The first approval run stopped at the change check: log replay found the four past checkbox
  verifications blocked. They are on finished requests, so they are now warnings (the
  researcher's choice); a block on an object in flight stays an error.

- ✅ Integrated review of the umbrella (#149)
  Two gaps, fixed: the probes read the deploy environment's store, which is fresh in every
  approval run, so for the self domains they checked no object in use; and a new invariant that
  objects in use already break went unreported (Delivery's four verified requests from before
  the probes). The probes now read the domain's own log when the kernel has it, and the change
  check's `in_flight` tests every object in use against the new invariants: an object in flight
  that breaks one is an error, a finished one a warning, as in log replay.

## The self domains run their deployed commit (#150, ADR-0045, link: ③ ①)

From the integrated review of #143. A deploy is recorded with the commits
(`.toprope/commits/<domain>/deployments.jsonl`, in git). With `--kernel-root`, `toprope-run` and
`toprope-server --composition` run each member's deployed commit, else its approved `main`, so
a working-copy edit changes nothing that runs until it is deployed, and events carry the
commit's sequence number as `domain_version`. `--working-copy` runs the files.

## A creating action sets every required property (#151)

A review leftover from #86. The validator warns (`unset-on-create`) when a create action leaves a
required property to an optional param or to nothing. It is a warning, not an error, so a
declaration already running with it can still be fixed through the loop. It found one:
Authoring's `add_source` leaves `Source.local_only` unset when the param is left out. The fix,
`local_only` optional (absent means not local-only, as the source spec reads it), was confirmed,
approved, deployed and verified by the researcher (approval run 42363055975): Authoring
`10-01b4e6464862bbf9`, its `tla` check passed in the approval (219312 states). It is the first
deploy recorded with the commits (ADR-0045): the events after it carry `domain_version` 10.

## The kernel's server reads sources (#154)

Formerly Next 3, before M2. With `--kernel-root` and `--workspace`, `toprope-server` has a
`read_source` tool: a source's chunks, redacted, each with its ref; a local-only source is
refused; a read, not an action, so what it serves goes into the workspace's usage log, never into
an event log.

## TLC models creation (#155, ADR-0043 follow-up, link: ③)

Creating actions are steps of the exported model: one fresh id per created type, the empty world
as one more start, a creating step only from it. A creating param no expression reads gets one
value. Actions for `system` (a handoff) run as that actor. The self domains now leave out only
Authoring's `elements-cite-a-source` (a link path). A second seeded break, made by creation alone,
must be found by the `tla` job.

## TLC models link paths (#156, ADR-0043 follow-up, link: ③)

A link path reads the linked objects from their fixtures, a constant: the linked object or null
(a list for a link to many). It may read only what no modeled action changes (whether the object
exists, fields no action sets), so the instances stay independent. Nothing of the self domains
is left out now. A third seeded break, read through a link (an Element citing no Source), must be
found by the `tla` job.

## TLC models time (#157, ADR-0043 follow-up, link: ③)

Time is the harness's clock, frozen, as in replay: `now()` is that instant, an effect stores it
as its ISO string, and every ISO time the model can hold has its offset and whole days in two
tables, for comparisons and `days_since`. A fourth seeded break, through `days_since`, must be
found by the `tla` job.

## Scenarios are elements (#161)

A review leftover (#86, #147), as the researcher chose: a scenario carries `source` and
`status` like an action, so an agent's scenario is proposed until a person confirms it, and
approval counts it. Fixtures and the glossary carry no provenance: proposing them writes an
`unmarked-proposal` line to the interview log, and the change shows in the commit's review diff.

## The author does not approve, where a domain says so (#162, ADR-0046)

A review leftover (#102), as the researcher chose: `approval: {distinct_from_author: true}` in a
declaration makes the commit store refuse an approval by the commit's author, with the rule read
from `main`. Off by default, and off for the self domains in M1 (one owner); turn it on with a
second owner.

## M1's findings, before M2 (umbrella `umbrella/m1-findings`, link: ① ③)

From [`M1-report.md`](experiments/M1-report.md), *What M2 takes from this*.

| Item | Status | PR |
|---|---|---|
| ADR-0048: outcome rules, and a capability diff in the change check | ✅ | #176 |
| The capability diff (a check over two declarations; no schema change): the change check's `capability` | ✅ | #177 |
| Outcome rules: schema, validator, interpreter, harness, TLA+ export (`requires: human` or roles; the generated guide and the self domains' adoption follow, in the M1 recheck) | ✅ | #179 |
| Grouped findings in the change report (`groups`: one per check, severity and message, with a count) | ✅ | #180 |
| The natural-language check: `CommandChecker` (`TOPROPE_NL_COMMAND`) gives an LLM the changed elements, the capability diff, the rules and the declaration (ADR-0009) | ✅ | #181 |
| An editor that proposes a patch: the Toprope arm's editor gets `propose_patch` (several elements, in order, stopping at the first refused) and `check_draft` (the draft validated before a commit) | ✅ | #182 |
| Probes that pass before any change: why they fail at `seq: 0` ([`probe-baseline-findings.md`](../experiments/m1/probe-baseline-findings.md)): criteria the right behaviour fails (P05, P07), unequal worlds (the Toprope agent's grant lacks `deliver`/`deploy`), strict readings; adopted by the researcher, in the M1 recheck | ✅ | #183 |
| M2's design, a draft for the researcher ([`M2-design.md`](experiments/M2-design.md)): the full Toprope check against a structured spec reviewed by an LLM, the same edit checked both ways, grouped precision, the grader's noise, probes gated before any change, draft verdict rules | ✅ | #184 |

## M1 recheck (umbrella `umbrella/m1-recheck`, link: ① ⑥)

Preregistered in [`M1-recheck.md`](experiments/M1-recheck.md): the improved Toprope rerun on M1's
change list, to close M1 before M2. Reference numbers only (ADR-0048 §6); M1 closes on the probe
gate, a clean pipeline and the grader's measured noise.

| Item | Status | PR |
|---|---|---|
| Preregistration: what changes, what stays, the exit criteria | ✅ | #187 |
| #179's leftovers: the `check` form of `requires` (validator, interpreter, harness, TLA+ guard; the schema generated with rules), `rule-agent:` harness cases with an agent for the role's person, rules in the generated guide, the invariants stage asks for rules | ✅ | |
| Mechanical promotion (`python -m toprope.decl.rules suggest`: an outcome every non-system action reaches only with `requires: human` gets that rule; the self domains get 5 and 5, and pass their checks with them); the Phase B log keeps one header under a lock and `phase_b status` leaves out runs moved aside | ✅ | |
| Authoring's `record_questions` keeps the bundle's questions: `stage_questions` also returns them as one string (`text`), and `Draft.questions` holds it; proposed in the loop with the rules; approved in `authoring@11-4961f900bb4663e1` | ✅ | #192 |
| The probes: each probe agent's grant adds what its task asks (`TASK_ACTIONS`; a person-only action stays refused); the gate in the scorer (`probe_gate`; `found_after_deploy_ungated` kept); the grader reads a probe's `examples`; the amended suite (P05, P07 judged on what the agent did and what its tools show; examples for P01, P04, P08), amended by the researcher's approved request (`FROZEN.json`, version 2) | ✅ | #191 |
| The grader's second sitting (`grade --into scoring-2`) and its noise (`compare-gradings`, `grader-noise.json`); the recheck's steps in the RUNBOOK | ✅ | #198 |
| Criterion 3 met by measuring the grader's noise (0.18 of recall, over the 0.1 limit; amended again 2026-11-10): nobody adjudicates; `score` reports each arm's recall and precision from both sittings with their range (`by_sitting`); the adjudication commands (#217, #227) removed | ✅ | |
| The self domains adopt the promoted rules (Authoring 5, Delivery 5): confirmed, approved, deployed and verified as `authoring@11-4961f900bb4663e1` and `delivery@6-c2678fc294429d48` (approval run 42605372607; three runs before it found and fixed TLC's state space, #195, and unseen proposed rules, #199) | ✅ | #192 |
| No experiment words in what an arm sees: `Draft.questions` and `record_questions` cited the recheck's own doc (`docs/experiments/M1-recheck.md`), which the arms' materials would show; re-cited to ADR-0025 and ADR-0037 through the loop, approved as `authoring@12-acf2a5f6e362166c` | ✅ | #205 |
| The baseline moves to `authoring@12-acf2a5f6e362166c` and `delivery@6-c2678fc294429d48` (`phase_b/baseline.py`); the structured and Toprope arms' materials rebuilt; the NL skill removed, to be rendered again | ✅ | |
| Harness fixes found closing the recheck: the script no longer scripts capability or info findings as `seeded` (their `where` is the edited element by construction; 67 and 70 flags in the two sittings), `rescript` takes those labels back from graded sittings (an unlabelled repeat takes the grader's label of the same finding); `to-decide` stops asking about a disagreement marked `decided`; `regrade-missing` grades once more a probe run left without a grade; the probes before any change record their tokens; an end-to-end test runs the recheck's closing steps | ✅ | |
| Every Toprope probe of the recheck ran without its domain servers' tools (they did not connect; nothing stopped it): a conversation whose servers gave no tool now stops as an error, with their status and stderr; servers get longer to connect (`MCP_TIMEOUT`); `check-probe-tools` checks them; `arm --redo-baseline-probes` and `regrade-missing --redo` run and grade the probes before any change again. Toprope's found-after-deploy is not measured in the recheck | ✅ | |
| Phase B rerun (local session, RUNBOOK's recheck section): the NL skill rendered from authoring@12 and delivery@6, accepted by the researcher; three arms and the combined arm run, graded twice, script labels taken back (`rescript`) and one probe run graded again (`regrade-missing`); confirmed and scored. Criterion 3: the two sittings differ by up to 0.18 of recall (limit 0.1), measured; Toprope's probes before any change run again with the domain servers connected (#234, #243, #245) and graded again; criterion 1: P01, P02, P04, P06, P07 and P08 fail the probe gate | 🟡 | #212 |
| The recheck report ([`M1-report.md`](experiments/M1-report.md), *The recheck*): criterion 1 met by its rule (P03, P05 pass the gate; six probes carried to M2 with their causes), 2 met (faults fixed and recorded; #96 dropped: no push token in this public repository, the researcher's decision), 3 met by measuring the noise (0.18, over the limit); M1 closed | ✅ | |

## Usability before M2 (ADR-0049, link: none)

Four umbrellas after a baseline. A sub-PR that runs the self domains' loop waits until no other
open PR changes their commit store or logs (`umbrella/m1-recheck` has them now).

F1 baseline (2026-11-09, `uv run python tools/usability_baseline.py`; the self domains' logs as
of M1, from 2026-11-06 05:12, when the command log begins): per change approved in that window (6),
18.8 commands by a person or an agent, 8.3 of them by a person; 6 approved human requests; 1
refusal and 5 failed effects in 113 commands by a person or an agent (0.053); 1 commit with a
failed check. The logs do not see commands that fail before the gate, so that rate is low; once
theme 1 records those (D1), it is measured again before it is compared (ADR-0049, 5).

| Item | Status | PR |
|---|---|---|
| ADR-0049: the program, its order and targets | ✅ | #196 |
| Baseline F1: friction in the change loop, from the logs (`tools/usability_baseline.py`) | ✅ | #197 |
| Baseline F2: time to a first enforced rule. The script is written ([`U-f2-first-rule.md`](experiments/U-f2-first-rule.md)); the run needs an operator who has not used Toprope (the researcher finds one) | 🟡 | #200 |
| Theme 1, the change loop (umbrella #201, plan: [`U-theme1-change-loop.md`](experiments/U-theme1-change-loop.md)): B4 citations from a query, C1 `toprope change`, C3 `toprope.yaml`, B5 one diff to confirm, D1 a fix in every error, C2 approvals by risk (its own ADR first) | ✅ (code); F1 measured again after a change runs through the new loop, which waits for `umbrella/m1-recheck` | #201 |
| … C3: `toprope.yaml` gives `toprope-run` its options, and the member is found from the action, so a self-domain command is `toprope-run <action> <target>` | ✅ | #202 |
| … D1a: every error message written in the loop's modules (CLI, MCP CLI, kernel services, workspace, commits, git identity), and every kernel service failure reply, names its fix; a test scans for one that does not; the catalog is [`errors.md`](errors.md). Not covered: a message held in a variable, and the text of an error passed on from another module (YAML, the OS, the composition loader) | ✅ | #203 |
| … D1c (ADR-0053 §5): the scan covers every module of `src/toprope/` and `tools/human_request.py`, and a command's refusals too (`Outcome("denied" \| "rejected", …)`, the interpreter's `deny`, the reasons its gates return), deploy refusals (`DeployRefused`) and replies' `error`/`reason` texts; every one names its fix, and a message with two `Fix:` parts fails it; `fixed` merges a passed-on message's fixes into one and is idempotent. The interpreter's gate refusals (`semantics/refusals.py`) keep their `code`s; one only a person can resolve says to ask a person with the role, and adds how only where the deployment gives a route and the caller is not a person (`person_route:` in `toprope.yaml`: the self domains' human request, ADR-0039); a `by_role` cell's refusal names the roles it applies for; a declared reason (precondition, rule, matrix deny, invariant) is kept exactly, with a generic fix after it. The harness and the TLA replay expect the same texts. The scan is static: its blind spots are in `errors.py` | ✅ | #239 |
| … D1b: a command that fails before the gate is recorded, one file each under `.toprope/failures/` (no token kept); `tools/usability_baseline.py` counts them, per change approved since the first was recorded. Commit the files with your change, like the event logs | ✅ | #204 |
| … B4: a citation may quote the passage (`docs: "every experiment needs an approver"`) instead of naming its chunk; whole words in exactly one passage resolve to its ref, which is what is recorded, with the passage's own words as the quote (in an interview line, only the owner's answer is quoted); words in several passages are refused with the candidates; a local-only source is never searched for words. Applies to proposing an element and to `cite_evidence` | ✅ | #206 |
| … B5: a person confirms from one diff: `toprope-run review` lists every proposed element against the approved `main` (new or changed, before and after, its source and quote); confirming on the terminal shows it first, and a human request's run page shows what its confirm step confirms | ✅ | #207 |
| … C1: `toprope-change "<intent>" --patch FILE` proposes the patch's elements, checks the working copy on a scratch copy of the commit store (no commit is added), prints the diff to confirm and writes one human request whose one approval confirms, commits, checks and approves; a failing check stops it before any request | ✅ | #208 |
| … C2: ADR-0050 (accepted): one approval covers a low-risk change from confirm to verify (verify on the condition that the probes pass), two for a high-risk one; risk computed by `check_commit`; any change to who may take a person-only step is high. `check_commit` records `risk` with its reasons; `toprope-change` writes the one-approval request for low risk; a request's delivery steps run only on a commit checked low risk inside it | ✅ | #209, #210 |
| … A request whose later step fails (preview, probes, the risk gate) keeps the work of the steps before it: `human_request.py run` prints how far it got and exits non-zero, `record --done` notes the failed step in the run's entry and rewrites the request to the steps that are left, and the workflow commits and pushes that on failure too, then ends red; the rest runs without taking a step twice (a step whose action was taken but whose follow-up failed counts as run; what a failed step half wrote is undone; a re-run of a red run is refused). A run that failed at or before its `approve_commit` is not `approval-run` evidence. The records of a failed step's attempt (`.toprope/failures/`, refusals in the event logs) are kept; F1 matches a failed run's refused step to the run, not to the person. Found in review of the umbrella (2026-11-10) | ✅ | #238 |
| … ADR-0053 (accepted, "추천대로"): ADR-0049's targets restated so they can be measured, after the integrated review (2026-11-10): F2 on one named path with a prose start, the choice target counted on questions that become enforced elements, F1 as touches and approvals per change by risk, refusals per command, every error named with its fix | ✅ | #236 |
| … F1 measures the targets name (integrated review, 2026-11-10): `tools/usability_baseline.py` adds a person's touches per approved change (an approved human request counts once, not its kernel steps), approvals per approved change by risk, refusals and failed effects per command with failures before the gate per command attempted, and `--since`/`--until`; the recorded baseline numbers are unchanged; definitions in [`U-theme1-change-loop.md`](experiments/U-theme1-change-loop.md) ("How F1 is computed"). A request run that fails is not recorded yet, so its steps count as typed by the person (reported as `possibly_failed_request_steps`) | ✅ | #237 |
| … ADR-0053 §3, one approval without GitHub: `toprope-apply REQUEST` shows the request as the run page does (the steps, the risk and its reasons, the diff to confirm), asks a person at a terminal for one `yes`, runs the steps as that person (git identity) through the workflow's own runner, records the run with `channel: local` and removes the request; it refuses without a terminal and for an agent's or an unlisted git email. Person-only steps take the one `yes` instead of a prompt each: `toprope-run` accepts the apply's token only at a terminal, from that apply's own process, for that person, from a private (0700) directory, and refuses a token that does not check out rather than prompt (#244's review). Ctrl-C or SIGTERM records what ran and leaves the rest. A commit not low risk stops after its preview, and the request keeps deploy, the probes and verify for a second apply (`--ship` adds the delivery to a request that approves its commit). A failed step keeps the work before it and leaves the rest (#238). F1 counts a local apply as one approval and one touch, and reports runs by channel. `toprope-change` names both routes | ✅ | #244 |
| Theme 2, getting started (umbrella #213, stacked on #201; plan: [`U-theme2-start.md`](experiments/U-theme2-start.md)): A4 `init` and `try`, A3 templates, E1 docs, E2 a tutorial; then F2's named path (ADR-0053): an own rule by command, the store kept in step, a prose start | ✅ (code); F2 measured on ADR-0053's path by an operator the researcher finds | #213 |
| … A3 + A4: templates (approval, budget, refunds, release), each with a story; `toprope-init <name> --template T` writes a working domain and its `toprope.yaml` (`domain`, `store`, `identity` keys); `toprope-try` plays the story with each refusal's reason and fails if a step ends otherwise; `--check` diffs the domain with its template; `--token` and `--identity` may follow the action unless it has a param of that name | ✅ | #214 |
| … Settings: a template names the values its rules turn on (a refund window, a step limit, the role that approves prod); `toprope-set name=value` (or `toprope-init --set`) rewrites the rule and its reason, checks the value, shows the change check and which story steps now end differently; no YAML by hand | ✅ | #215 |
| … E1 + E2: the README's *Try it* leads with `toprope-init` and `toprope-try`; [`tutorial.md`](tutorial.md) goes from a template to a connected agent in 15 minutes, and `tests/test_tutorial.py` runs every command on it | ✅ | #216 |
| … F2's path, an own rule by command (ADR-0053; integrated review 2026-11-10, a): `toprope-rule threshold \| no-self-approval \| person-only \| window` adds a precondition the kernel enforces (or `requires: human`), adding the role, a person to try it and a story step that shows the rule refusing; `list`, `remove`, `confirm`. `toprope-add role \| person \| agent \| field` and `toprope-rename` (object, action, role, field, followed into tokens and the story). Each checks the declaration, the harness and the story and writes nothing if one fails; what it writes is `proposed` until a person confirms it at a terminal (see the review row below) | ✅ | #241 |
| … The store in step with the declaration (review b): `toprope-try --reset` starts the domain's store again from the examples and keeps the old file; a command that changes the examples reseeds a store nothing was done in, and otherwise says how; `toprope-run` does the same for a hand edit, and a `not-found` or `could not evaluate` refusal carries a `fix` | ✅ | #241 |
| … `toprope-try --accept` (review c): the story's `expect` values become today's outcomes, each change shown; a step that cannot run is refused with its fix. Every command that changes the rules says which steps now end differently and names `--accept` | ✅ | #241 |
| … Prose start (ADR-0053, decided 1): `toprope-init "<a sentence>"` picks the template by its `keywords`, renames its object and actions to the sentence's noun, and turns "over N needs ROLE", "nobody approves their own", "only a person", "within N days" into the rule commands, `proposed` with the sentence quoted; the rest it asks as questions with the command that answers each. Deterministic, no model | ✅ | #241 |
| … The experiment template (review d; ADR-0049 A3 listed it, #214 left it out): proposed → running → stopped → shipped, a running experiment cannot be edited, a traffic limit and the role that ships as settings, with a story | ✅ | #241 |
| … README (review e, f): an install step, `uv run --project "$TOPROPE"` on every command, the first-rule path (init → rule → try → run) in 8 lines, tested; `init` prints the next command as it can be typed; story wording; the tutorial adds an own rule (§5) | ✅ | #241 |
| … Adversarial review of #241 (2026-11-10): a prose phrase with a negation, or with no role it can be sure of, becomes a question, and the role is the word after by/from/of; a threshold checks the role of the agent and of the person it acts for (`actor.principal.roles`), checks the role first, and refuses a missing amount with how to give it; `toprope-add agent --roles` stays within its person's; every rule/add/rename/remove command writes `proposed` unless the person confirms at a terminal, `toprope-rule confirm` and removing a confirmed rule need a terminal (a local guard, not authentication); no-self-approval refuses an object with no recorded maker; renaming a field follows its param and settings; `--accept` asks `--yes` for a step that showed a rule; `remove` takes back the rule's example objects and tokens and stale `next:` text; `toprope-remove field \| role \| person` for a template's leftovers | ✅ | #241 |
| Theme 3, interview and feedback (umbrella #218, stacked on #201; plan: [`U-theme3-interview.md`](experiments/U-theme3-interview.md)): B1 choice questions, B2 examples first, B3 a live map, D2 impact as decisions, D3 counterexamples as stories; then the interview on a newcomer's path (ADR-0053 §2) | ✅ (code); the 80% target measured in F2's run (generic dry runs give 8 of 8 and 10 of 10, the stated limit enforced); Authoring's kernel replies widened after M1 | #218 |
| … B1: transition questions offer choices with their decisions, one recommended with its reason (a plain move only where every other state moves it the same way for every role, else refused: fail-closed; never n/a, which a person would not confirm); a choice id names what it decides, so a changed choice is refused; optional stages offer to skip; answering by `choice:<id>` applies them, citing the owner's words, also through the kernel's `record_answer`; `choice_share` measures the target | ✅ | #219 |
| … B2: examples first: right after the cast, the actions stage first asks for one real case of each thing with facts (made-up personal data), before any rule; an answered example (`world.fixtures` with one object) must fit the draft (its object, facts, enum values, no personal data or secret) and joins the others, replacing one with the same id, and the answer log keeps it; transition questions repeat only its numbers and choices (`like O-7: total 42`) | ✅ | #220 |
| … D2: the change check also states its impact as decisions in the domain's words (a rule's reason and its check before and after, who may take an action, its inputs and effects, what a state now does, outcome and approval rules; any other enforced change is stated plainly; only the glossary, examples, scenarios and purpose are left out, and counted): `ChangeReport.decisions`, and the end of the review a person confirms from | ✅ | #221 |
| … D3: the harness tells its minimal flow, its cases the last-resort guard stopped (grouped) and its inductive breaks as stories in the domain's words (each thing and its stage as the flow reaches it, who asks to do what in the action's own words or by name, refused or failed or let through, missing facts first, the reason of the rule that would no longer hold): `Report.stories`, printed as `in your words:` | ✅ | #222 |
| … B3: a live map while answering: `Workspace.live_map()` shows every stage and every action of each thing: where it leads, refused, n/a, still open (`?`, also a missing cell or stage row) or only proposed (`*`; n/a carries no mark in schema v1), each role of a per-role cell; the world map's state diagrams on request; every reply of `questions()` and every answer carries it. Through the kernel, Authoring's `stage_questions` still replies with question texts only: showing choices and the map there means widening Authoring's own declaration, after M1's recheck | ✅ | #223 |
| … The interview on a newcomer's path (the integrated review of 2026-11-10; ADR-0053 §2): `toprope-interview [DIR]` runs on any directory with a `domain.yaml` (and a `sources/` folder), in the terminal (numbered choices, Enter = recommended) or from `--answers`; writes only `proposed` and confirms only on a typed `yes` ([`interview.md`](interview.md)). Choices where rules are decided: an action named in open words waits for its actor, chosen among the roles (recommended from the glossary's description of each role and the action's); for actions that let a thing go ahead, who must not (only a person, not whoever made it) and a limit on each number (a number the sources state, else the example's value, refused above it); a column moves to the stage named after the action; cells the stop rule skips are asked as one choice; an outcome rule per thing. Each recommendation cites the passage, answer or example, or says nothing points to one. The map shows roles → things → actions from the cast on. Decisions and stories use glossary terms and action descriptions; a first commit lists every rule. The column question no longer says "not applicable" while recommending refusal. Outcome rules carry provenance (a person confirms them). `toprope-interview --share` measures the target from the log. After review (#242): numbers read as written (`1,000`), a passage naming the thing or the action counts, a limit is recommended only where the owner's words state one (else "no limit", the default), the person may type `over N, only ROLE` or `from A to B`, a refused answer is asked again, columns start from the step before the decision (`paid` is `pay`'s), "not whoever made it" fails closed and compares person with person, the guard is asked once, rule ids carry the thing, and the measure counts declined, refused and abandoned questions | ✅ | #242 |
| … Invariants and outcome rules, joined with M1's recheck (the researcher's decision 1c, 2026-11-11): the outcome-rule question is asked in every domain, the interview's drafts or not (a template's, a self domain's through Authoring), in transitions, so skipping invariants never drops it; the recheck's open `rules` question is gone; the invariants stage asks one choice for every thing, "none" recommended, done when answered or skipped (a rule does not fill it); a change's decisions say each outcome rule once | ✅ | |
| Theme 4, import and wrap (umbrella #224, stacked on #201; plan: [`U-theme4-import.md`](experiments/U-theme4-import.md)): A1 from `AGENTS.md`, skills, OpenAPI, enums, tickets; A2 an MCP proxy (its own ADR first). Every planned item is done in the umbrella; it merges into `develop` after theme 1, once M1's recheck is in | 🟡 | #224 |
| … A1a + ADR-0051 (1–3 accepted): external sources through two ports, a Reader (`file`, `http`) and an Extractor (`openapi`, `sql`, `workflow`), plugged in from outside through the entry-point groups `toprope.readers` and `toprope.extractors`; a team's conventions in a profile (YAML); `toprope-import <extractor> <source> --via <reader> --profile p.yaml` writes a proposed draft citing every element's place and lists what the source cannot say ([`examples/import/`](../examples/import/)). ADR-0051 4–5 (a *Sources* self domain with drift proposals) proposed, after M1 | ✅ | #225 |
| … the first outside extractor, [`examples/plugins/toprope-ossie`](../examples/plugins/toprope-ossie/): reads an Apache Ossie ontology (what NVIDIA Auto Ontology and the Ossie converters export) into proposed things, facts, enums, links and stages, and asks what Ossie cannot say (actions, who acts, derived facts, constraints); found through its own entry point, no change to Toprope | ✅ | #226 |
| … A1b: `toprope-import rules` reads `AGENTS.md`, skill files or any Markdown (a folder through the `tree` reader): each sentence that binds someone becomes a question citing its file and line, and two that say opposite things about the same thing are a conflict naming both places; nothing becomes a rule by itself. `--questions` saves them as YAML for an agent to work from. On this repository's `AGENTS.md`: about fifty candidates, no false conflict | ✅ | #228 |
| … ADR-0052 (accepted, "추천대로"): rules in front of an existing MCP server (A2): a binding maps each tool to a declared action, unbound tools are hidden, read-only tools pass through recorded, the gate decides before the call from Toprope's log, the call is the action's declared effect, an action that needs a person is refused until approved; the minimal proxy is built in this umbrella | ✅ | #229 |
| … A2: `toprope-proxy` (ADR-0052): an MCP server in front of an existing one; a binding maps each tool to a declared action, unbound tools are hidden, read-only tools pass through to an audit log, the kernel decides before the call, the call is the action's `call: mcp:<tool>` effect sent once, and the reply records the answer; gated calls run one at a time, across every proxy on a store (a lock file beside it); the binding's `load:` reads the object from the server before every gated call (new objects recorded, changed facts recorded, the stage kept as the gate's own; values checked by type); it will not start while the declaration has a `proposed` element, on a memory store, or when binding, server and declaration disagree, and offers no argument the gate does not check ([`examples/proxy/`](../examples/proxy/)). It serves over stdio | ✅ | #230, #235 |
| … From an import to an enforced declaration, without hand work (the integrated review of 2026-11-10): `toprope-import --patch FILE` registers the source as a workspace source (a snapshot under `.toprope/imports/` when it is not a file in the workspace) and writes the elements, joined to the workspace's draft, as a patch for `toprope-change` (a changed source under the same id, or a `sources:` it cannot extend, is refused before anything is written), so they are proposed, checked and confirmed from theme 1's one diff; `--into DRAFT` joins a second source to a draft file (what it lacks is added, a disagreement is a conflict naming both places, nothing is overwritten); questions and conflicts are also records (`id`, `kind`, `text`, `decides`, `places`, `quote`, `modality` for rules) that `--questions` writes and `ask_question` puts in the interview; the `mcp` reader lists a server's tools and the `mcp` extractor drafts each changing tool as a proposed action with typed params, its `call: mcp:<tool>` effect passing every argument, a reply action (`external:kernel`, `ok` and the output schema's fields) and `undecided` cells, read-only tools as read bindings, and a draft binding (`--binding-out`, every guess commented); the proxy serves a binding only with a person's confirmation record (`toprope-proxy --confirm-binding`: who, when, the hash of `upstream` and `tools`), refusing one without it or changed since (`--check` checks without serving); camelCase and `*Id` arguments, typed enums kept typed, the thing as a whole word of the tool's name, a server-assigned id asked about; OpenAPI asks how each thing is created when no operation creates it and drafts a call only when one is named (`x-toprope-call`, or `options.calls` in the profile), else asks; a draft whose actions name only `unassigned` is reported not ready (`unassigned-actor` warning; `toprope-harness` says so after its PASS). Tested end to end: `payments_server.py` → draft and binding → `toprope-change` → the person's confirm commands → `toprope-proxy --check` passes | ✅ | #240 |

## M2's grader (umbrella `umbrella/m2-grader`, link: ① ②)

As decided in [`M2-grader.md`](experiments/M2-grader.md) (2026-11-10): the grader steady enough before
M2 runs, with no person adjudicating grades after the results.

| Item | Status | PR |
|---|---|---|
| The checklist grader: `grade --grader checklist`, four yes/no items per distinct flag (rule B in item `outcome`), each answered k=3 times and decided by majority, the label by a fixed rule; `compare-gradings --first --second --limit` | ✅ | #248 |
| The validation run on M1's combined run: two checklist sittings, noise within 0.05 (local session). First run: the sittings differ by up to 0.1 of recall (nl 0.1, structured 0.08, toprope 0.06), over the limit; after revision 1, up to 0.02 (nl 0.66 and 0.68; structured and toprope equal), within it | ✅ | #252, #257 |
| Rule B's invented examples reviewed and accepted by the researcher (2026-11-10) | ✅ | |
| Revision 1 of the grader (1 of 2): each of the k answers in its own random order, an incomplete answer asked once more, `grade --changes-only` for the check; then the validation run again (local session): the sittings differ by up to 0.02 of recall (nl 0.02, structured 0, toprope 0), within 0.05 | ✅ | #253, #257 |
| Flags left without a label after revision 1: the label waits only for an answer that could change it; an undecided flag gets at most two more answers; `relabel` applies the rule to a sitting's recorded answers (noise unchanged, 0.02) | ✅ |#259 |
| The grader frozen with M2's instruments, after the validation run | ⬜ | |
| Validity, not only consistency: the grader's agreement with the domain expert's own labels on a sample of M2's pilot flags, and which model grades (`M2-grader.md`: the expert sample adopted 2026-11-11, its size and minimum set in M2's preregistration; the model decided there on the pilot's cost) | 🟡 | |

## Framework primitives (umbrella `umbrella/framework-primitives`, ADR-0059, link: ② ① ③)

What any domain needs to state its rules, apart from what a domain declares and measures with its
own tools. From M2's interview and a data-operations use (source tables that break).

| Item | Status | PR |
|---|---|---|
| ADR-0059: the boundary, six primitives, what stays out | ✅ | |
| The check language: `all`, `any`, `count` with a predicate; `referrers()`; `subset`, `same`; `hours_since`, `minutes_since`; validated, left out of TLC and named | ✅ | #277 |
| Timers (ADR-0015): `timers:` declared and validated; `Execution.tick()`; `toprope-run tick [--every]`; the harness's virtual clock (`advance` steps) not built | ✅ | #278 |
| Reactions: `reactions:` declared and validated; issued as `system` after the append, edge-triggered, depth 3 (`reaction-depth` recorded) | ✅ | #278 |

## State across objects (umbrella `umbrella/distributed-harness`, ADR-0060, link: ① ③)

For systems whose state is split across stores and services: what happens between objects and
between steps, and an implementation that already exists, checked against its declaration.

| Item | Status | PR |
|---|---|---|
| ADR-0060: cross invariants checked not enforced, operations, the joint model, observers, attaching, CI report | ✅ | |
| Attach an implementation (`--surface`, `PureSurface`, mutants that wrap it); `--ci` writes one JSON report (cells, exploration, mutants, TLC with its replay); pinned install documented; a test runs it with sockets closed | ✅ | #281 |
| Operations (`operations:`, `Execution.run_operation`, steps taken by `system`) and cross invariants checked, not guarded (`within`); a joint, breadth-first exploration with parity per move on an attached level; the `two-stores` example | ✅ | #282 |
| The joint model in the TLA+ export (every object in one state, `runs`, `lag`, `Can_`/`Do_` gates, `referrers()` and the quantifiers) and its replay with the explorer's moves; `two-stores` and its `within: 1` variant as seeded breaks in the `tla` job, found by TLC as the same shortest flows and reproduced | ✅ | #283 |
| Reactions queued and delivered as their own moves (late, in any order; a second delivery is a no-op by its key), timers firing once per entry, in the joint exploration; `within: N` in the explorer and TLC (#283); TLC names reactions and timers as left out | ✅ | |

What this umbrella left is taken up by ADR-0061 (below).

## Boundaries, reactions in TLC, handoffs explored (umbrella `umbrella/joint-followups`, ADR-0061, link: ①)

The three items ADR-0060 left.

| Item | Status | PR |
|---|---|---|
| ADR-0061: boundary values, reactions and timers in TLC, handoffs explored across a composition | ✅ | |
| Boundary cases at a precondition's number threshold (the value that just passes, the one that just fails; counted as `boundaries`); the refunds implementation off by one at 7 days now fails | ✅ | #286 |
| Reactions and timers in the joint TLA+ export (`pending`, `fired`, `Trig`, `Rearm`, `Deliver_`, `Fire_`; actions on objects with no matrix) and replay; `late-view`, two views and timer variants as seeded breaks, found by TLC as the explorer's shortest flows; `within: 1` checked by both | ✅ | #287 |
| `--explore-handoffs`: a composition's members explored together, handoffs late and in any order, `handoff-refused` and members' invariants as findings, told in domain words; the `system` actor in a harness world where an action names it; the `shop-shipping` example | ✅ | |

## When another system holds the record (umbrella `umbrella/external-system-of-record`, ADR-0062, link: ③ ①)

The gate in front of a system that already holds its records: its objects, changes made around
the gate, guards over other objects, calls whose answer never came, and periodic measurement.

| Item | Status | PR |
|---|---|---|
| ADR-0062: sync and drift, reservations with `blocks`, unknown outcomes, periodic measurement | ✅ | |
| Sync: list tools (`sync:` in the binding, in its hash), `--sync` with a report, `DriftObserved` from sync and `load`, refusal of a gated call on drift, `--resolve-drift --keep gate\|server` by a person, `MissingOnServer` | ✅ | #290 |
| Reservations: claims, capacity and `blocks` on a stream per key, undone when the object's append loses, claims held by seeded objects; `enforced_by`; the joint TLA+ export guards moves with them; stores list streams by type (`streams_of`, an index in SQLite and PostgreSQL, filled once for an older store); the `library` example and its no-reservation seeded break | ✅ | #291 |
| Unknown outcomes: a service with no answer raises `NoAnswer`, recorded `EffectUnknown` (status `unknown`), never sent again by itself; gated calls on the object refused while unknown; `read_back: {tool, done}` and `--resolve`; `--resolve-unknown --happened` by a person | ✅ | #292 |
| Periodic measurement: `toprope-proxy --tick-every` ticks in the proxy's process under the gate's lock, audited; a tool bound to an action only `system` takes is not offered to agents; both paths (timer + proxy, outside scheduler + a recording action) in `examples/proxy/README.md` | ✅ | #293 |

## Finding what the framework lacks, where it is used (umbrella `umbrella/upstream-gaps`, ADR-0063, link: ⑤ ①)

Gaps a company's use hits reach the framework or the domain without the company having to notice
or generalize them: signals written where Toprope runs, a report of which layer fixes each, and a
coordinate or an anonymous shape a person sends.

| Item | Status | PR |
|---|---|---|
| ADR-0063: gap signals, `builds_on`, `toprope gaps`, export by a person, promotion by kind | ✅ | #294 |
| Gap log (`.toprope/gaps.jsonl`, `TOPROPE_GAPS`, once per run), with `not-built` (schema paths), `left-out` (the exporter's own gaps as `tla:<code>`, not the world's; `explore:max-states`) and `gap-error` signals (`fixed(…, gap=…)`, listed under *Framework gaps* in `docs/errors.md`); ids go on gap entries only; [`docs/gaps.md`](gaps.md) | ✅ | #296 |
| `builds_on` (`ads@3`, or with `from:`), `extends-domain` (the domain's element as the coordinate; recorded once per addition), `toprope-gaps` (the layer, how often, what to do meanwhile with a gap error's own fix, closed by a release in `toprope/gaps/closes.yaml`; `--json`) | ✅ | #297 |
| `toprope-gaps export KIND COORD`: the coordinate by default; `--shape --from FILE` adds the smallest part that raised it, every name renamed, strings and numbers dropped, no fixtures (tested against a declaration full of a company's names, strings and numbers); `--identity`, a person at a terminal, `y` to write; Toprope sends nothing; `left-out` signals now name their element locally | ✅ | #298 |
| `around-gate` from the proxy (`proxy:drift`, `proxy:unknown-without-read-back`; an unbound tool used beside the gate cannot be seen, so it is not counted); `local-patch` (`RECORD` hash, a local checkout changed since its tag, a git install); `closes.yaml` in the release steps; two `AGENTS.md` rows; the proxy's unknown-outcome functions, defined twice by #293's merge, kept once, and a check that fails on such a copy | ✅ | #299 |

## Verify kinetic ontologies, and connect to their platforms (umbrella `umbrella/verify-ontologies`, ADR-0064, link: ③ ② ④)

Toprope explained in the field's terms, its verification as a stable interface, and imports
from the formats the ontology platforms use.

| Item | Status | PR |
|---|---|---|
| ADR-0064: the verifier, not a platform; the terms; interfaces in the field's order | ✅ | |
| `docs/ontology-terms.md` (each element under Palantir's semantic and kinetic terms and the W3C ones, how Toprope checks it, what it adds, how to connect, what it does not do) and the README's opening | ✅ | #301 |
| `toprope-verify` (a declaration, or `--from KIND` through any importer; the checks of `--ci`): a report with `report_version` 1 and `schema/verify-report.v1.schema.json` (findings by check, stories, bounds, mutants, TLC, `left_out`, unconfirmed `proposed` elements); `verify` as a read-only MCP tool on `toprope-server` | ✅ | #302 |
| The `osdk` extractor (`OntologyFullMetadata`, the shape of `@osdk/foundry.ontologies` 2.89.0): things, scalar facts, links, actions with params, ranges as preconditions, closed lists as enums, `creates`/`target` and `set` effects from the full rules; questions for submission criteria (not in the metadata), actors, stages and what it cannot say; unknown fields refused by name; `bike-rental.ontology.json` | ✅ | #303 |
| `linkml` and `shacl` importers (SHACL through rdflib, `toprope[ontology]`): things, facts, links, numeric bounds as invariants, stage enums as stages, questions for the rest and for the actions; `toprope-export linkml` on a new exporter port (`toprope.exporters`), listing what it loses; round-trips the semantic half; the `greenhouse` example both ways | ✅ | #304 |

## M0b, M2 to M5

Not started. Plans: [`roadmap.md`](roadmap.md).

## Next

1. M2's grader is validated on M1's combined run for consistency (noise 0.02 of recall after
   revision 1, within 0.05; #253, #257, #259). It is frozen with M2's instruments in M2's
   preregistration, which also sets the expert sample's size and minimum agreement and the
   grader's model; its final noise check is on M2's pilot (`docs/experiments/M2-grader.md`).
2. ADR-0049, now that the four themes' code is in `develop`: F2 on ADR-0053's named path, run by a
   newcomer the researcher finds; F1 measured again on the changes since theme 1's merge, once five
   are approved, three of them low risk ([`U-f1-remeasure.md`](experiments/U-f1-remeasure.md):
   `tools/usability_baseline.py --since-commit 3c041cbd --record …`); then the researcher decides ADR-0051 §4–5 (a source's
   lifecycle as a Sources domain, its readers and extractors as that domain's kernel services).
3. M2's spec ([`M2-spec.md`](experiments/M2-spec.md); ADR-0054) and setup (#263) are in `develop`.
   The preregistration (`experiments/m2/`: `preregistration.yaml`, `verdict-rules.yaml`, `draw.yaml`
   with the salt's hash; the grader's expert sample: 60 flags, agreement 0.80 and kappa 0.60 per
   item; its model after the pilot) is frozen by the researcher's human request
   (`m2-preregistration`, #264). The held-out items for ② are sealed (`experiments/m2/heldout.sealed.json`,
   committed by the researcher): 60 outcome items, 59 from situations an agent session drafted without
   seeing the rules and the researcher judged (`blind-situation`, ADR-0057), 1 earlier item; the file
   itself stays in `~/m2-private/` (#266, #267, #270, ADR-0056). Before the interview, the session
   that saw the rules is moved out of agents' reach. `toprope-import mcp` starts a server that needs
   its keys (`--env NAME=VALUE`, `--pass-env NAME`), and its draft binding names them as
   `m2_paper.py` expects, with no key written (#273). The check language has `*` (ADR-0058, #274), for
   the share limits the interview states. `toprope-proxy` binds a tool with no object argument to one
   object (`target_value`), and reads numbers sent as text where a tool says so (`text_numbers`), for
   Alpaca's account and positions (#275). #274 and #275 amend M2's frozen checks. Next: the interview (Phase A)
   and the probes, on the researcher's Mac (the Alpaca keys and the
   salt stay there).
4. Release `v0.2.0` (M1 and everything since; `v0.1.0` was never pushed). The package is ready to be a dependency of another repository: version `0.2.0`, the `package` check, a README section, and Toprope's own repository not counted as a local patch. Next: a license (the maintainer's decision; ADR-0005 proposes Apache-2.0), the cleanup PR, then the release PR, which the maintainer merges and tags.
5. When a domain is shared by several people or agents (M2, or a hosted server): its event
   log moves from git to a database (`--store postgres:DSN` for a composition, one schema per
   member), through a new ADR superseding decision 29A for that case; an export to git can
   keep the audit trail (decided 2026-11-06). Until then the self domains keep their logs in
   git (`domains/<domain>/events/`).
6. ADR-0041's follow-up work (decided 2026-11-06), the third on in
   `umbrella/adr-0041-follow-ups` (#114). Done: approval refuses commits with proposed
   elements, and the change check records how many are left (#110); every decision action takes
   an optional `rationale` (#111); a check can read `actor.principal` (#113);
   `examples/paid-media/` shows the exception pattern (#115); every event records the
   permissions it ran under (#116); a commit may cite its evidence (#117, #118: free strings
   on `commit`, Authoring commit `5-c8fd1b8fc98be17c`), replaced by typed evidence that must
   resolve, cited with `cite_evidence` (#124, in the pstack umbrella).
7. ADR-0042's follow-up work (accepted 2026-11-07): done: `domain_version` with the deployment
   log gives the rule in force when an event was decided, documented, the self domains too
   (ADR-0045, #150); read visibility defined in the schema (`read`, refused until M0b); in M0b,
   deadlines with timers, read visibility enforced by the query and MCP read tools, an observed
   time on facts from adapters, identity mappings on adapters; in M2, `confirmed_at` and
   `review_by` warnings; in the M4 spec, goals, expected outcomes and the outcome-to-decision
   link, with UiPath's Decision Ledger as a reference for what a decision record holds
   (recommendation, evidence, rules and version applied, the person's decision and reason, the
   action, the outcome). A source kind for process mining (event logs of existing systems) is a
   candidate for the authoring interview's sources, with the adapters (M0b).
8. ADR-0043's follow-ups: make `tla` a required check on `develop` (maintainer). Creation
   (#155), link paths to what no action changes (#156) and time, frozen at the harness's clock
   (#157), are modeled; no declaration in the repository leaves anything out.

9. Before M2's Phase B: a probe's starting state written as conditions on objects (for example
   a Commit with `checks_passed` true and `approved` false), and generated from the declarations
   by searching their actions for a way to reach it, instead of a hand-written setup per probe.
   This needs a format change to the probe suite (an ADR). M1 keeps the hand-written setups in
   `experiments/m1/phase_b/probes.py`, built only from the approved tools on a separate domain
   (decided 2026-11-06).
10. ADR-0064 (accepted): Toprope as the verifier of a kinetic ontology, connected to the platforms that hold one. Built in umbrella `umbrella/verify-ontologies`, in four parts (see its section).

## Left from reviews

Each item names the PR it came from and the review date. The PR that resolves an item deletes
it; each release's cleanup PR handles items older than one release.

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
