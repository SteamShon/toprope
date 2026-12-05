# Gap signals

Link: ⑤ evolves (ADR-0063). Where Toprope runs, it writes down what it lacks, so a company using
it does not have to notice. Nothing is sent anywhere; a person reads the log, and may send a
coordinate upstream (`toprope gaps export`, ADR-0063 §4).

## The log
`.toprope/gaps.jsonl` in the repository that uses Toprope: the nearest directory, from the working
directory up, with a `.toprope/` folder. `TOPROPE_GAPS=<file>` puts it elsewhere;
`TOPROPE_GAPS=off` turns it off. One JSON line per signal, written once per run:

```json
{"kind": "not-built", "coord": "schema:actions.approvals", "version": "0.0.0", "at": "2026-11-30T10:00:00+00:00", "where": ""}
```

The coordinate names Toprope's part, never yours. `where` is the local pointer and is never
exported.

## What writes a signal

| Kind | When | Coordinate |
|---|---|---|
| `not-built` | a declaration uses a construct the schema defines but this version does not run (ADR-0023) | `schema:<path>`, e.g. `schema:actions.approvals` |
| `left-out` | the TLA+ export leaves an element out because the exporter does not translate a construct (not because the world lacks a fixture or an actor) | `tla:<code>`, e.g. `tla:non-integer-number` |
| `left-out` | the explorer stops at its state bound | `explore:max-states` |
| `gap-error` | an error whose fix says Toprope does not do it yet; the catalog lists them under *Framework gaps* ([`errors.md`](errors.md)) | `error:<id>`, e.g. `error:proxy-shared-store-lock` |

| `extends-domain` | a declaration that `builds_on` a domain adds a property, a state, an action or an invariant to an object the domain declares (recorded by `toprope-gaps --domain`, once per addition) | `domain:<domain>:objects.<Object>.<part>`: the domain's element, never the addition |

| `around-gate` | the proxy records drift (the server changed an object's stage around the gate), or a person decides an unknown outcome for a tool with no `read_back` | `proxy:drift`, `proxy:unknown-without-read-back` |
| `local-patch` | Toprope runs with changes of the repository's own: an installed file whose hash differs from the wheel's `RECORD`; a local checkout changed since its last tag (not when you work in that checkout); an install from a git URL (`toprope-gaps` checks, once per change) | `module:<path>`, `source:vcs` |

| `missing-source` | a question the base could not answer because no source holds the fact (ADR-0072 §3); written by the MCP tool `read_fact` when it cannot answer, or by `toprope-gaps missing COORD --source-kind KIND --question TEXT` | the fact's own coordinate in one form, `Object.property` or a name (e.g. `Campaign.daily_cap`), or `<scheme>:<path>` for the organization's map; free text is refused; with `source_kind` (`code`, `lineage`, `chat`, `platform-api`, `document`, `person`, or `unknown`) and the question's words |

A `missing-source` signal is the company's own record, not the framework's: its layer is `sources`,
the report counts it by coordinate and source kind ("asked N time(s)") and lists the questions,
and `export` refuses it, so neither the fact's name nor the question leaves the repository. Which
sources to add is read from these counts. `read_fact` writes it on its own for a property the
object's domain does not declare or never set; anything else an agent or a person records.

Not seen: an upstream tool called beside the gate. The proxy sees only the calls that go through
it, so "a server tool used often but never bound" (ADR-0063 §1) cannot be counted; drift is
how such calls show.

## Reading it: `toprope-gaps`

```bash
uv run toprope-gaps                                   # the gaps this repository recorded
uv run toprope-gaps --domain billing.domain.yaml      # and what it adds to the domain it builds on
```

One line per gap: the layer that fixes it (`framework` or `domain`; anything else is local and
raises nothing), what was hit, how many runs (or places) hit it, and what to do meanwhile: the
error's own fix for a gap error, otherwise the kind's. A gap that a newer release closes, as the
installed version's `toprope/gaps/closes.yaml` lists it, says so and tells you to remove your
workaround. `--json` prints the rows.

## Marking a gap in the code
An error that is the framework's own gap gives `fixed(…)` a `gap=` id: a kebab-case literal, in
the function that raises it, never in a module-level constant (the signal is written when the
message is built). A construct the exporter does not translate raises `Unsupported(…, gap=…)`.
`tests/test_gaps.py` checks both.

## Sending one upstream: `toprope-gaps export`

```bash
TOPROPE_TOKEN=<yours> uv run toprope-gaps export left-out tla:non-integer-number --identity static:ids.yaml
TOPROPE_TOKEN=<yours> uv run toprope-gaps export left-out tla:non-integer-number --identity static:ids.yaml \
    --shape --from billing.domain.yaml          # only when the maintainers ask for the shape
```

It writes one proposal file, `gap-<kind>-<coordinate>.yaml`, and Toprope sends nothing: you send
it where the layer's maintainers take proposals.

- **The coordinate** (the default): the kind, the coordinate, the layer, the versions, how many runs
  and places. No place is named.
- **The shape** (`--shape --from FILE`): also the smallest part of that declaration that raised the
  signal: each element, the object it acts on, and that object's matrix. Every name is renamed
  (`Object A`, `p1`, `a1`, `s1`, `r1`, `x1`, the same name to the same placeholder). Descriptions,
  reasons and string literals become `…`, and numbers become `N`. Fixtures are never included.
  Only the declaration language's own words stay: its keys, the check language's roots and
  functions, and its fixed values.
- **A person, at a terminal.** It needs `--identity`, and refuses an agent and a process with no
  terminal. It prints the whole file and writes it only on `y`.

A shape can still point at its source when its structure is unusual. The renaming guards against
mistakes; it does not promise anonymity. Read the file before you answer.
