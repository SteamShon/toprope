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

`around-gate` and `local-patch` come with the rest of ADR-0063.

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
