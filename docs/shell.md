# toprope-shell

Link: ③ ④. A declaration served as plain HTML over the gate (ADR-0068): people see each object
and its state, what they may do and why something is refused, and take actions, approvals and
operations through Execution. Agents keep using MCP ([`server.md`](server.md)).

```bash
uv sync
# on your machine (binds 127.0.0.1): sign in once with a token, or as your git identity
uv run toprope-shell --domain my.domain.yaml --store sqlite:events.db --identity static:tokens.yaml
uv run toprope-shell --domain my.domain.yaml --store sqlite:events.db --identity git

# on a shared host in the company's network, behind its sign-in proxy (which does TLS)
TOPROPE_JWT_KEY=... TOPROPE_JWT_AUDIENCE=toprope uv run toprope-shell --domain my.domain.yaml \
  --store postgres:"host=127.0.0.1 dbname=toprope" --identity jwt --host 0.0.0.0 --secure-cookie
```

The token file and the JWT settings are those of `toprope-server`. A host other than this
machine is refused unless `--identity jwt`: a token file or a git email there would let anyone
who has one act as that person from anywhere on the network.

## What it shows

Everything is generated from the declaration (the schema defaults of ADR-0008):

- **Home:**
  - each object type, counted by state;
  - the open work: approvals still collecting, and operation runs that stopped;
  - the operations.
- **A list per object type:** its id, state, properties and links, filterable by state. An
  action that creates an object of that type has its form linked here.
- **The detail of an object:**
  - its fields and links, and the objects pointing at it;
  - its history, with who did what for whom, and the approvals recorded;
  - the approvals in progress, per action and params, with what is still needed;
  - each action, marked "You may" (a link to its form) or refused with the gate's code and
    reason.
- **An action's form:**
  - one field per param, by its declared type: a list for an `enum`, the ids of the type for a
    `ref`, a number field for `integer` and `number`;
  - the preconditions that are checked;
  - the approvals it needs.

  The page after submitting shows the gate's outcome: done, `pending` with what is still
  needed, or refused. "What the gate returned" shows it as MCP returns it.
- **Operations:** start one with its params, and follow its run step by step, fan-out items
  included. A run that stopped is open work, and running it again with its id resumes it. The
  list of runs is kept by the shell's process; the steps themselves are in the store.

The shell never decides anything itself. A post goes to the gate as it is: an object that is not
there, or a value that does not fit, gets the gate's refusal.

## Security

- **Sessions:**
  - a person signs in once into a session cookie (`HttpOnly`, `SameSite=Strict`, and `Secure`
    with `--secure-cookie`);
  - on a shared host, every request carries the JWT and there is no session cookie;
  - agents cannot sign in.
- **Forms:** every form post carries a per-session token. A post without it is refused (403) and
  changes nothing, and a sign-in posted from another site is refused.
- **Pages:** they cannot be framed or cached and run no script (`Content-Security-Policy:
  default-src 'none'`). What an object holds is escaped.

## A base representation

A `*.representation.yaml` next to the declaration that targets its domain refines the views
(ADR-0068 §3; the format is in [`domain-schema.md`](domain-schema.md#representation-layer-adr-0008)).
`--representation FILE` names one, and `--no-representation` serves the defaults. The shell reads:

| Part | What it does |
|---|---|
| `views.<Type>.list.columns` | the list's columns, after the id |
| `views.<Type>.list.sort` | sorts by that field; `-field` sorts descending |
| `views.<Type>.list.group_by` | one table per value of that field |
| `views.<Type>.detail.sections` | the detail's sections, each with its fields. The fields left out follow under *Other fields*, so nothing is hidden. |
| `views.<Type>.detail.actions` | which actions appear, in that order. Each still shows as allowed, or refused with the reason. |
| `forms.<action>.fields` | the order of the form's fields; the others follow |
| `forms.<action>.confirm` | a box the person ticks before the form is sent. It is a check in the browser: the gate decides with or without it. |

- **Checked at start.** The file must match `schema/representation.v1.schema.json`, and every
  name in it must be in the domain interface. Otherwise the shell does not start, and the error
  names the fix.
- **Reported, not ignored.** What the first slice does not read yet is listed when the shell
  starts and on the home page: a board view, a section's `component`, `aliases`, and the
  interface range in `targets.interface`.
- **Overlays are refused.** A host overlay is not read in this slice.

[`examples/recall/recall.representation.yaml`](../examples/recall/recall.representation.yaml)
is an example.

## The `shell` harness level

```bash
uv run toprope-harness --domain my.domain.yaml --levels model,shell
```

- **What it does:** it takes each case as a person's form post, each person signed in with their
  own session, and compares the outcome with the model's (ADR-0068 §4):
  - the outcome page's words must say what the gate returned;
  - the actions marked "You may" must be the model's allowed actions.

  A difference is a parity finding.
- **Who goes elsewhere:** agents and the system are not shell callers, so their commands go to
  Execution.
- **Not a default level,** so the usual run takes no longer.
