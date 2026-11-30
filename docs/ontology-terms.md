# Toprope in ontology terms

Link: ④ shared language (ADR-0064). What Toprope does, in the words people who build ontologies
already use. Palantir's Foundry is named below only to compare. Toprope claims no compatibility
with it.

**In one sentence:** Toprope is a gate and a verifier for the **kinetic** part of an ontology
(its actions, with their preconditions and effects). It checks each request against the rules,
and it checks whether the rules themselves can be broken, before a change to them ships. It
connects to the platform that holds the ontology. It does not replace that platform.

## The two layers

Palantir describes an ontology as holding:
- **semantic** elements: objects, properties, links, "the nouns";
- **kinetic** elements: actions, functions, dynamic security, "the verbs".

Toprope's declaration covers both. The W3C formats (OWL, SHACL, LinkML) cover the semantic layer
only.

### Semantic: what there is

| Palantir | W3C / LinkML | Toprope | How Toprope checks it |
|---|---|---|---|
| object type | `owl:Class`, `sh:NodeShape`, LinkML class | `objects.<Type>` | schema validation |
| property | `owl:DatatypeProperty`, `sh:property`, slot | `properties` (type, enum, optional) | every write is checked against the type |
| link type | `owl:ObjectProperty`, `sh:class`, slot with a range | `links` (from, to, cardinality, required) | `referrers()` reads them in rules; the explorer and TLC follow them |
| object set, search | SPARQL query | read tools on the MCP server (`get_object`, `history`, `allowed_actions`); `referrers()` in rules | |
| constraint over an object | SHACL constraint, LinkML class rule | `invariants` with `scope: aggregate` | the gate refuses a write that breaks it; the harness tries to reach one |
| constraint across objects | SHACL-SPARQL constraint | `invariants` with `scope: cross` (ADR-0060), `reservations` (ADR-0062) | the explorer and TLC search every order of the writes |
| interface (shared shape, inheritance) | `rdfs:subClassOf` | **none** | |

### Kinetic: what can be done, and what it changes

| Palantir | W3C / LinkML | Toprope | How Toprope checks it |
|---|---|---|---|
| action type, parameters | none | `actions`, `params` | |
| submission criteria | none (a LinkML precondition validates an instance, not a request) | the actor rule, `preconditions`, and the transition matrix: which action is allowed in which state | the gate on every request; the harness tests every cell of the matrix and the values on each side of every threshold |
| action rules (edits) | none | `set` effects | the harness checks the state after each action on every level (model, execution, MCP, your own implementation) |
| side effects, writeback webhook | none | `call:` effects to kernel services and upstream tools, with a reply action (ADR-0028); `toprope-proxy` in front of an existing MCP server (ADR-0052) | a call with no answer is recorded as unknown, not retried blind (ADR-0062) |
| Automate (schedule, object change) | SHACL 1.2 rules derive triples, but trigger nothing | `timers`, `reactions` (ADR-0059) | TLC models them, delivered late or twice (ADR-0061) |
| multi-step process | none | `operations`: several writes in order, with retries and resume (ADR-0060) | the explorer stops each run after every step and checks what still holds |
| function (logic as code) | none | the check language; derived values (`functions`) are M0b | |
| dynamic security | none | actor rules by role and relation; an agent acts for a person under a grant (ADR-0016) | |
| action log, edit history | PROV-O, if mapped | the event store: every event, with its actor and cause | |
| ontology change proposal, review | none | the change loop (`toprope-change`), commits, a person's approval; agents only propose (ADR-0041) | each change is shown with what it breaks before approval |

## What Toprope adds: verifying the rules themselves

A platform checks one request against the rules when it is submitted. Toprope also asks whether
the rules allow a state nobody meant to allow:

- **The generated harness**: every cell of the transition matrix, every precondition at its
  thresholds, every invariant, on every level the declaration runs on.
- **Mutants**: seeded breaks of the rules (a dropped role, a skipped precondition). The harness
  must catch each one. If it misses one, the checks themselves have a hole.
- **The joint explorer**: every interleaving of actors, operations stopped or failed after each
  step, reactions delivered late or twice, handoffs between domains arriving in any order. Each
  break comes with the shortest flow that reaches it, told in the domain's words.
- **A model check by TLC**, a second oracle independent of Toprope's own (ADR-0043).
- **Change safety**: a change to the rules is checked like a code change, and shows which
  scenarios it breaks before a person approves it.
- **Gaps**: where Toprope cannot check something, it says so (`toprope-gaps`, ADR-0063).

```bash
uv run toprope-verify shop.domain.yaml --json report.json --tlc tla2tools.jar   # every check, one report
uv run toprope-verify api.yaml --from openapi --domain shop                     # a draft from what you have
```

## Connecting it to your platform

| Interface | What it does |
|---|---|
| MCP | `toprope-server` serves the declaration's actions as tools, and `verify`, so a platform's agent can check a proposed change; `toprope-proxy` puts the rules in front of an MCP server you already have |
| `toprope-verify` | one report with `report_version`, its shape in [`schema/verify-report.v1.schema.json`](../schema/verify-report.v1.schema.json); `--from KIND` verifies what an importer drafts |
| `toprope-import linkml \| shacl` | the semantic layer from a LinkML schema or SHACL shapes (with numeric bounds as invariants, and a question for the actions neither format has); `toprope-export linkml`: the semantic layer out, with every part LinkML cannot hold listed, and from LinkML its generators give OWL, SHACL and JSON Schema |
| `toprope-import openapi \| sql \| workflow \| mcp \| rules \| osdk` | a proposed draft from what you have; `osdk` reads an OSDK `OntologyFullMetadata` JSON. Its submission criteria are not in that metadata, so each becomes a question |

Imports write `proposed` elements only. What the source cannot say becomes a question, and a
person confirms the draft before anything runs.

Not yet (ADR-0064 §4): a SPARQL endpoint, OWL reasoning, subclass hierarchies, and an export
back to the OSDK shape.

## What Toprope does not do

- **Data integration and an object store at a platform's scale.** Your platform holds the data.
- **An application builder.**
- **Interfaces and subclass hierarchies.**
- **OWL reasoning.** OWL assumes an open world, where an unstated fact is unknown. A gate must
  decide on what it has, so it reads a closed world, as SHACL does.
- **A SPARQL endpoint.**

These are the platform's work, or not built yet ([`STATUS.md`](STATUS.md)).
