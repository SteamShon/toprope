# ADR-0068: The shell's first slice: a view of a declaration over the gate, for M2

- Link: ③ works as built (the UI a dependent repository gets is used for real in M2), ④ shared
  language (labels and refusals come from the declaration) · Status: **proposed**, 2026-12-03.
  ADR-0067 decided that M2's UI is one Toprope generates from the company's declaration, as M0b's
  first slice built for M2, scoped in its own record ("이대로 가자", 2026-12-02). Drafted by the
  assistant.
- Amends: ADR-0017 §3 and §6. The shell's first form is Toprope's own view spec, not A2UI,
  before any blocker is shown. ADR-0008 stands: the layers, the interface boundary, actions only
  through Execution.

## Context
- **What exists:**
  - the domain interface (ADR-0008, `decl/interface.py`), the hashed list of objects, fields,
    links and actions other layers compile against;
  - the representation schema (`schema/representation.v1.schema.json`), and commits that carry
    a representation next to a declaration;
  - the gate, served over MCP (`toprope-server`, ADR-0017 §1).
- **What does not:** the representation compiler, `toprope-shell`, A2UI rendering and the UI-level
  harness (roadmap, M0b).
- **What M2 needs (ADR-0067).** A company runs the change flow generated from its overlay. People
  need to see, without an agent:
  - each object and its state;
  - what they may do, and why something is refused;
  - what approvals and fan-out runs are still open.

  They also need to propose, accept and merge. It has to run inside the company's network, from
  the repository that depends on the domain package. M2 measures this in daily use.
- **A2UI is in public preview** (ADR-0017 §6). A React and CopilotKit shell is a TypeScript build
  that a company repository would also have to host. The fallback ADR-0017 already allows, a view
  spec of Toprope's own from the same representation layer, keeps the first slice in the Python
  core.

## Decision (proposed)

### 1. `toprope-shell`, a web view of one declaration over the gate
```bash
toprope-shell --domain change-flow.domain.yaml --store sqlite:flow.db --identity static:tokens.yaml --port 8766
```
- **One process,** served by the core, with Execution in process (ADR-0017's embedded shape).
- **Plain HTML from the server,** with no build step and no script a page needs in order to
  work.
- **Sign-in** through the same Identity port as `toprope-server`: static tokens, git, or JWT. A
  person acts as themselves. Agents keep using MCP.

### 2. What it shows, generated from the interface
The views are ADR-0008's first layer, the schema defaults, built from the domain interface.
- **Home:** each object type, with a count per state, and the open work (pending approvals,
  running or stopped operation runs).
- **List per object type:** its id, state and properties, filterable by state.
- **Detail of one object:**
  - **Its fields:** properties, links (followed to the linked object) and referrers.
  - **Its history:** from the event store; who did what and when; approvals recorded.
  - **What the signed-in person may do:** each action the declaration names for the object,
    marked allowed or refused. A refused one shows the refusal's reason and fix, as Execution
    gives them (matrix, rule, precondition, reservation, approvals still needed).
- **An action form:** one field per param, by its declared type. Submitting it goes through
  Execution and shows the outcome: done, `pending` with what is still needed, or refused with
  the reason.
- **Operations:** start one (its params), and follow a run's steps and fan-out items, written,
  stopped or refused. Resume a stopped run where the declaration allows it.

### 3. A base representation may refine it
A `*.representation.yaml` next to the declaration (ADR-0008's second layer) may set a list's
columns, a detail's field order and grouping, and where actions appear. The first slice reads
`views` (`list` and `detail`) and `forms`. Other parts of a representation are reported as not
used yet, never silently ignored.

### 4. The shell is a harness level
- The harness gains a level, `shell`. It takes each case through the shell's form posts with
  the same identities, and compares the outcomes with the model's, as it does for `mcp`.
- A difference is a parity finding. So the shell cannot allow, refuse or word anything
  differently from the gate.
- This is the first piece of M0b's UI-level harness.

### 5. Not in this slice
A2UI and CopilotKit, host overlays and custom components, views an LLM composes on request,
board views, branding, and translation of labels.

## For M2
- The company repository serves the change flow with `toprope-shell` next to `toprope-server`.
  The identity file maps each person's token to their team's role, and stays with the company.
- Views that only make sense in the domain package's field (its maps and cards) stay the
  package's. The shell links out to them where the package gives a link.
- What M2 measures is the researcher's to preregister (ADR-0067). For example, whether people
  use the shell to change a shared value rather than going around it.

## Open questions (for the researcher)
1. **Plain HTML or React.** Server-rendered pages keep it in Python, with nothing to build or
   host separately. A React page is nearer A2UI later. The recommendation is plain HTML now.
2. **Labels in Korean.** The declaration's descriptions are in English. Do the company's people
   need Korean labels in the first slice, through representation aliases (ADR-0008 §4), or later?
3. **Where it runs.** On a developer's machine, on a shared host in the company's network, or
   both. This decides whether the first slice needs JWT sign-in or static tokens are enough.

## Consequences
- **Built as an umbrella:**
  1. the shell's server, sign-in and the home and list views;
  2. detail, history and allowed or refused actions;
  3. action forms, approvals and operations;
  4. the `shell` harness level;
  5. reading a base representation, and the docs.
- **Examples:** in unrelated domains (the recall example has approvals and fan-out), as for
  ADR-0066.
- **Roadmap:** M0b's shell starts here. A2UI rendering remains the target behind the same view
  spec, and the representation compiler grows from §3.
