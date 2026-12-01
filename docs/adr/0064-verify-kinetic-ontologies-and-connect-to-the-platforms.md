# ADR-0064: Verify kinetic ontologies, and connect to the platforms that hold them

- Link: ③ works as built, ② model is right (Toprope checks the rules a platform runs), ④ shared
  language (it is explained in the words the field uses) · Status: **accepted**, 2026-11-30. The
  researcher saw that nobody, the researcher included, could tell what Toprope already does, and
  asked for two things: importing ontologies people already have, and explaining Toprope in the
  industry's terms. The researcher chose to align with Palantir's own description, to connect to
  the open-source platforms rather than become one, and to start by focusing on verification
  ("확인하고 ADR부터 써서 진행해줘 … 인터페이스로 잘 연동되게만 챙기면 … 탑루프는 베리파이에
  집중하는 게 맞을 것 같아, 시작은"). The facts below were checked by the assistant on
  2026-11-30; their sources are listed at the end. Drafted by the assistant.
- Extends: ADR-0049 A1 and ADR-0051 (importers and their ports), ADR-0052 (`toprope-proxy`),
  ADR-0060 §6 (the `--ci` report).

## Context
- **What Toprope already is, in the field's words.** Palantir describes its Ontology as holding
  - **semantic elements**: objects, properties, links ("the nouns");
  - **kinetic elements**: actions, functions, dynamic security ("the verbs").

  An action type bundles edits to objects, properties and links. **Submission criteria** must
  all pass before it runs. **Rules** make the edits, and **side effects** (webhooks,
  notifications) run around them. **Automate** fires effects on a schedule or on object changes.
  Toprope's declaration has each of these:

  | Palantir | Toprope |
  |---|---|
  | object types, properties, link types | `objects`, `properties`, `links` |
  | action types, parameters | `actions`, `params` |
  | submission criteria | the actor rule, `preconditions`, the transition matrix |
  | rules | `set` effects |
  | side effects, writeback webhooks | `call:` effects to kernel services and upstream tools (`toprope-proxy`) |
  | Automate | `timers`, `reactions` |
  | action log, edit history | the event store |
  | ontology proposals on a branch, reviewed | commits, the change loop, a person's approval |

- **Toprope adds what those platforms leave out: verification.**
  - Palantir's own test run applies submission criteria and object security; it checks one
    submission.
  - Toprope also checks whether the rules themselves can be broken, and what a change to them
    breaks:
    - the generated harness;
    - the joint explorer, which tries every order of a flow, and every point at which it can stop
      or fail;
    - TLC's model check;
    - change safety, so a changed rule shows what it breaks before it is deployed.

  Nobody can see this from the outside: the researcher could not either.
- **The open-source field.** Several projects build an ontology platform in the open (Ontos,
  Operational Ontology, Helix Foundry, ibl.ai ontology, foundry-ontology-open). What they share:
  - every one gives agents its tools through **MCP**;
  - those aiming at Palantir compatibility exchange the ontology in the shape of the **OSDK
    `OntologyFullMetadata`** JSON;
  - none defines its ontology natively in OWL, SHACL or LinkML; those appear only as export
    bridges.

  Palantir itself exports its ontology definition as a JSON file, and says not to depend on its
  shape.
- **The W3C formats cover the semantic half only.**
  - SHACL validates shapes, and its draft 1.2 Rules derive triples.
  - LinkML has class rules with pre- and postconditions over an instance's slots.
  - Neither has an action with parameters, a precondition tied to an invocation, or an effect.
  - OWL assumes an open world: what is not stated is unknown. A gate must decide on what it has,
    so it reads a closed world, as SHACL does.

## Decision

### 1. Toprope is the verifier of a kinetic ontology, not a platform
- Toprope checks that an ontology's rules hold, and gates the actions that would break them. It
  does not become a platform: no data integration, no object store at a platform's scale, no
  application builder.
- A team keeps its platform, open-source or not, and connects Toprope to it.
- Other formats are imported into the declaration and exported from it. The declaration stays
  the one source of truth: it is what the harness, TLC and the gate read.

### 2. It is explained in the field's terms
- **A page, `docs/ontology-terms.md`,** shows each Toprope element under the Palantir term
  above and the W3C one beside it. For each part it names what Toprope verifies and what it
  leaves out (interfaces, functions as code, the application layer). It uses only the two layers
  Palantir's documentation names, semantic and kinetic. A third, "dynamic", appears only in
  others' descriptions, so it is not used.
- **The README opens with what Toprope is in those terms:** a gate and a verifier for the
  kinetic part of an ontology, which checks the rules themselves, not only each request.
- **Palantir is named only to compare.** Toprope claims no compatibility it has not tested, and
  uses no one else's branding.

### 3. Interfaces, in the order the field uses them
1. **Verification as a contract.**
   - `toprope-verify` takes an ontology, as a declaration or through any importer below. It runs
     the harness, the mutants, the explorer and, given a pinned jar, TLC (the `--ci` run of
     ADR-0060 §6).
   - It writes one JSON report with a `report_version` and a published JSON Schema
     (`schema/verify-report.v1.schema.json`).
   - The report is the stable output other tools build on. It holds:
     - the findings, each with its shortest flow told in the domain's words;
     - the bounds explored, and whether the exploration was complete;
     - the mutants, and which of them the checks killed;
     - TLC's verdict;
     - what was left out of each check.
2. **MCP.** The same verification is one MCP tool, `verify`, on `toprope-server`, so a
   platform's agent can ask whether a proposed change to the ontology breaks a rule before a
   person approves it. Toprope already serves its gate over MCP (`toprope-server`,
   `toprope-proxy`).
3. **Import from the OSDK metadata shape.**
   - An extractor, `osdk`, reads an `OntologyFullMetadata` JSON. It is a built-in plugin on the
     existing port (ADR-0051).
   - Object types, properties, link types and action types with their parameters become
     `proposed` elements.
   - Submission criteria and rules become preconditions and effects where the check language
     can say them.
   - Function-backed logic, interfaces and anything else it cannot say become questions, not
     guesses (ADR-0049 A1). The draft never runs until a person confirms it (ADR-0041).
   - The extractor is pinned to the shape of a named OSDK version, and refuses a field it does
     not know, naming it, rather than dropping it silently.
4. **Import from LinkML and SHACL** for the semantic half: classes, slots and shapes become
   objects and properties; cardinality and constraints become invariants. Both are closed-world
   checks, which is how the gate reads them.
5. **Export the semantic half** to LinkML (and through LinkML's own generators to OWL, SHACL
   and JSON Schema), with a list of what the export loses: the matrix, the actions and their
   effects.

Importers and exporters are plugins on the existing ports, so a platform's own adapter can be
installed without changing Toprope.

### 4. Not now
- **A SPARQL endpoint** over the gate's record.
- **OWL reasoning**, and subclass hierarchies in the declaration (Palantir's interfaces).
- **An export to the OSDK shape.** Writing back to a platform waits until a platform user asks
  for it (ADR-0059 §1's second domain).

## Consequences
- **Built as an umbrella, in this order:**
  1. the terms page and the README;
  2. `toprope-verify`, its versioned report and schema, and the MCP tool;
  3. the `osdk` extractor, tested on an ontology written for the test in an unrelated domain;
  4. LinkML and SHACL import, and the LinkML export, each with its loss report.
- **Each importer is tested on a source written for the test.** No platform's documentation or
  data is copied into the repository.
- **Unchanged:** the declaration language, and every existing command.

## Rejected
- **OWL or RDF as the core representation.** It has no actions and no time, and it assumes an
  open world. The gate, the harness and TLC would each need the dynamics bolted on beside it.
- **Building the platform too** (object store, pipelines, an application builder). Others are
  doing it, in the open. Verification is the part no one else does.
- **A three-layer "semantic, kinetic, dynamic" framing.** Palantir's documentation names two.
  The third would be our own guess at their words.

## Sources (read on 2026-11-30)
- **Palantir Foundry docs.** Read as search excerpts: the site was not reachable from the
  session that checked them.
  - palantir.com/docs/foundry/ontology/overview and /ontology/core-concepts: the semantic and
    kinetic elements;
  - /action-types/overview, /action-types/rules and /action-types/test-run: submission criteria,
    rules, side effects, test runs;
  - /automate/overview: Automate's conditions and effects;
  - /ontology-manager/export-import: the JSON export, and the warning not to depend on its
    shape.
- **Projects.** Each repository's README and license were read from a clone:
  - github.com/ebragas/ontos (Apache-2.0): the OSDK `OntologyFullMetadata` shape, submission
    criteria, MCP;
  - github.com/gura105/operational-ontology (MIT);
  - github.com/HelixDB/helix-foundry (Apache-2.0);
  - github.com/iblai/ontology (MIT);
  - github.com/cloudbadal007/foundry-ontology-open (MIT).
- **Neutral formats:**
  - LinkML: linkml.io, its class rules, and its generators (`owlgen`, `shaclgen`, `jsonschemagen`);
  - SHACL: w3.org/TR/shacl and the 1.2 Rules draft.
