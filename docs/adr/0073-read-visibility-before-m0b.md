# ADR-0073: Read visibility is built before M0b, and covers refusals

- Link: ③ works as built (what a surface shows is what the declaration allows), ④ shared language
  (who may see a fact is declared once, beside who may change it) · Status: **proposed**, 2026-12-06.
  Drafted by the assistant at the researcher's request ("2->3->1": this draft is step 3). The
  decisions marked **(decide)** are the researcher's.
- Builds on: ADR-0042 §3 (read control: declared visibility, defined now, built in M0b), ADR-0068
  (the shell), ADR-0072 (decision records, `read_fact`). Amends ADR-0042 §3's timing and its rule
  that visibility "limits what is shown, never what is checked" (`docs/domain-schema.md`), for
  refusals only. Changes no link or hypothesis.

## Context

ADR-0042 defined `read` on object types and properties, the roles that may read them, and left it
unbuilt until M0b, when the query tools would let agents read history. Loading refuses it today
(`not-built`, `schema:objects.read` and `schema:objects.properties.read`). Three things have changed
since then:

- **Surfaces that read are already built.** The shell (ADR-0068) shows every field of every object
  and its history to anyone who signs in. `read_fact` (ADR-0072) answers facts to agents over MCP.
  `get`, `history` and `allowed_actions` have been there since M0a.
- **Refusals now show values (#372–#374).** A precondition's refusal says the value of each `target`
  path its check reads, followed through links, so an agent can fix its request. In the paid-media
  PoC's item 3 this is what let agents act on a refusal instead of stopping. It also showed values
  the caller's own tool had hidden from its listing (round 3: pacing, days since a change).
- **The only protection is all-or-nothing.** A domain that declares any `read` would hide every
  check in every refusal ("its declared check"), but such a domain cannot load. So today nothing
  can be hidden, and `docs/domain-schema.md` says so.

A company putting a gate in front of agents with different roles (an agency's analyst and a client's
approver; a seller's staff and an outside agent) will have facts some callers must not see: a
contract cap, a margin, another client's budget. Until `read` is built it cannot declare them, and
every refusal and every shell page shows them.

## Decision

### 1. `read` is built now, as its own umbrella, ahead of the rest of M0b
Loading accepts `read` on object types and properties. ADR-0042 §3's rules stand:

- without `read`, every role may read;
- an agent must meet it both for itself and for its principal;
- an object type the caller may not read is reported as not found; a property it may not read is
  left out;
- the gate, invariants, the harness, `system` and `external:kernel` read everything.

- **(decide)** When. *Recommended*: now, before the rest of M0b. The shell and refusals already
  expose values, and M2 runs on a company's domain (ADR-0067). *Alternative*: keep it in M0b and,
  until then, tell companies not to put hidden facts in a domain (`docs/domain-schema.md` says this
  today).

### 2. Every surface that reads applies it, in one place
One function decides what a caller may see of an object: `visible(domain, object, caller)`. It
returns the object with the properties the caller may not read removed, or nothing. Every surface
goes through it:

| Surface | What changes |
|---|---|
| MCP `get`, `history`, `read_fact`; CLI `get`, `history` | the object, each event's payload and state, filtered; an unreadable object is not found |
| the shell (ADR-0068) | lists, detail, history, forms (a param that prefills from a hidden property is left empty), open work |
| `allowed_actions` / `action_options` | an action on an object the caller may not read is not listed |
| refusals (§3) | values and checks, per path |
| decision records (ADR-0072) | a fact the caller may not read shows its coordinate and source, not its value |
| `missing-source` | unchanged: it records that no source holds a fact, not the fact |

The harness gains a **leak check**. For every case at every level, the outcome a caller receives
(reason, state, events) must contain no value of a property that caller may not read. The check
seeds each hidden property with a value that appears nowhere else in the world, so a leak is found
by looking for it. This is how the rule is enforced: a surface added later that forgets `visible`
fails the harness.

### 3. A refusal shows what the caller may read, and names whom to ask for the rest
Replaces the all-or-nothing "its declared check". For each path a failed check reads:

- if the caller may read it, the refusal shows its value as today (`now target.daily_budget is 300`);
- if not, the refusal says the path exists and that its value is hidden from the caller, and names
  the roles that may read it: `target.account.max_daily_budget is hidden from you (readable by: lead)`.

- **(decide)** Whether the check itself is quoted when it reads a hidden path. *Recommended*: yes.
  The rule (`params.daily_budget <= target.account.max_daily_budget`) is the domain's, and an agent
  that knows a cap exists can stop or ask instead of guessing. Only the value is the secret.
  *Alternative*: quote the reason only, without the check, when any path is hidden. This is safer
  when the shape of a rule is itself sensitive, but agents then stop, as round 2 showed.
- A check that reads a hidden value is still an oracle: a caller can probe it with different params
  (try 600, try 500). Toprope does not stop probing. The declared reason, the audit log of refusals
  and the rate limits of the deployment do. This is written in `docs/domain-schema.md`.

### 4. Storage is out of scope
`read` limits what Toprope's surfaces show. It does not encrypt the event log or the commit store.
A domain whose log is in git (decision 29A) is readable by whoever can read the repository. A
domain with hidden facts and callers outside the team keeps its log in a database
(`--store postgres:DSN`, STATUS Next 6). The docs say so next to `read`.

## Consequences

- Implementation, as an umbrella, in order:
  1. `visible` and loading `read`;
  2. the MCP and CLI read tools;
  3. refusals (§3);
  4. the shell;
  5. decision records;
  6. the harness's leak check, shown to fail on a surface that skips `visible`.

  Each part goes in its own sub-PR, with tests that fail before it.
- `closes.yaml` gets `schema:objects.read` and `schema:objects.properties.read` in the release that
  ships it. A repository that recorded them as `not-built` is told to declare them.
- The PoC reruns its round-3 condition with pacing declared `read: [lead]` for the agent's role.
  The expected result is that the refusal no longer shows it, and the agent still stops or asks.

## Rejected

- **Leave it to the host's access control** (ADR-0042 §3, option b). The refusal text is written by
  Toprope from the declaration, so no host can filter it without parsing it.
- **Hide every value in every refusal when any `read` is declared** (today's rule). It undoes
  #372–#374 for the whole domain, and agents go back to stopping on facts they could have seen.
- **Field-level encryption of the log.** It answers a storage question (§4), not what a surface
  shows, and it needs key management Toprope does not have.
