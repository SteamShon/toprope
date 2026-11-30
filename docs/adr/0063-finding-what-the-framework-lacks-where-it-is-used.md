# ADR-0063: Finding what the framework lacks, where it is used

- Link: ⑤ evolves (the framework and its domains change from what their use finds), ① iterate
  safely (a gap is found by a check, not by luck) · Status: **proposed**, 2026-11-30. The
  researcher asked for the way a gap found in a company's use reaches the framework or the
  domain, without the company having to see or generalize it ("A 해줘 … 인터널에서는 일반화하는
  역량이 없잖아 … 발견도 못할 수 있어"). Drafted by the assistant. The researcher accepts it,
  or changes it, before it is built.
- Extends: ADR-0049 (every error names its fix), ADR-0052 (`toprope-proxy`), ADR-0059 §1 (the
  second, unrelated domain decides what is the framework's).

## Context
Toprope is used in three layers:

| Layer | Holds | Who keeps it |
|---|---|---|
| **Framework** | Toprope: the schema, the kernel, the harness, the proxy | Toprope's maintainers |
| **Domain** | A field's concepts and rules, with nothing of one company (for example, advertising) | The domain's maintainers |
| **Internal** | One company's declaration built on a domain, its bindings, tools and data | The company |

What is missing is found at the bottom, in the internal layer, when real work hits it. ADR-0062
came about this way: a person read a memo about one use, saw four gaps, and wrote them up in
unrelated domains. That route does not scale:

1. **The internal layer cannot generalize.** It sees one use. Whether a gap is the framework's,
   the domain's or its own needs other uses to compare with (ADR-0059 §1), and it has none.
2. **The internal layer often does not notice.** It uses Toprope; it does not study it. A gap
   looks like ordinary work: a script run beside the gate, a rule left as a comment, a field set
   by hand. Nobody files what nobody saw.
3. **What goes up can carry what must not.** A gap explained in the company's own words carries
   its concepts, names and numbers. The internal layer is not the one to judge what is safe to
   send, and an agent there should not send anything.
4. **The upper layers cannot look down.** Toprope's maintainers cannot read a company's
   repository, and should not.

So finding a gap, placing it in a layer and generalizing it are the framework's work. The internal
layer should only have to read what the framework found, and send it if it agrees.

**Where this runs.** "The framework finds it" does not mean the upper layers watch the internal
one. Toprope is installed in the internal repository and runs there: the schema check, the
kernel, the harness and the proxy are the company's processes, on the company's machines. The
places where a gap shows are already in that code (a refusal, an omission, an error). The
framework's code, running there, writes a line to a local file at those places. The upper layers
see nothing until a person sends something (§4). A compiler's warnings work the same way: the
compiler runs on your machine and tells you, and its authors never hear of it.

## Decision

### 1. The framework records gap signals where it runs
Where Toprope already refuses, leaves something out, or sees work done around it, it writes a
**gap signal** to a local log, `.toprope/gaps.jsonl`, in the repository it runs in. For a gap that
shows in work going through Toprope, nobody has to notice. A signal holds its kind, its **framework coordinate** (below), the framework's version,
and how often and when it was seen. It also holds a pointer into the local repository, which is
never exported.

| Kind | Raised by | Coordinate |
|---|---|---|
| `not-built` | a declaration key the schema reserves for later (`NOT_YET`), or a validation issue marked as a missing capability | the schema path |
| `left-out` | an element the TLA+ export leaves out (`Export.left_out`), a harness level that skips it, an explorer that hits its bound | the exporter's reason code |
| `gap-error` | an error from the catalog that the framework marks as a gap: its fix says the framework does not do it yet | the catalog id |
| `around-gate` | the proxy: a server tool called often enough to matter but never bound, drift that keeps coming back on the same property, unknown outcomes a person keeps resolving for a tool with no `read_back` | the proxy's signal code |
| `extends-domain` | the internal declaration adds a property, state, action or rule to an object its domain declares (§2) | the domain element's path |
| `local-patch` | the internal repository runs the framework with a patch of its own (a version pin with patches) | the patched module |

- **Catalog ids.** Each entry of `docs/errors.md` gets a stable id. An entry is marked `gap` in the
  source, beside its `fixed(…)`, so the scan that builds the catalog also lists the gap errors.
- **Cost.** A signal is a line in a local file, written where the refusal or the omission already
  happens. Nothing is sent anywhere.
- **What it cannot see.** Only work that goes through Toprope's code raises a signal:
  - **Seen:** a declaration checked, a harness or TLC run, a call through the proxy, the comparison
    with the domain (§2).
  - **Seen only by its traces:** a script that changes the server beside the gate. The proxy sees
    the drift it leaves, not the script.
  - **Not seen:** work that never touches Toprope, such as a rule kept as a code comment or a job
    that edits the database directly.

  Those gaps are still found by people and reviews, as now. Signals narrow what people must catch,
  and do not replace them.

### 2. An internal declaration names the domain it builds on
`builds_on: <domain>@<version>` in the internal declaration names the domain declaration it
extends. Toprope can then compare the two mechanically. What the internal layer adds to the
domain's own elements is an `extends-domain` signal: it may be the domain's. What it declares on
its own objects is local, and raises nothing.

### 3. `toprope gaps`: what was hit, and which layer fixes it
`toprope gaps` reads the log and prints one line per gap, in plain words:
- what was hit, and how often;
- **which layer can fix it**, by rule:
  - **framework:** `not-built`, `left-out`, `gap-error`, `local-patch`, `around-gate`;
  - **domain:** `extends-domain`;
  - nothing else is raised, so everything else stays local;
- what to do meanwhile: the local workaround the signal's fix names;
- whether a newer framework or domain version closes it (§6).

The person in the internal layer reads this list. They do not need to know how Toprope works to
read it.

### 4. What leaves is a shape, and a person sends it
`toprope gaps export <gap>` writes a **proposal file** for one gap. It holds only:
- the framework coordinate, the signal kind, the versions, the counts;
- a **shape**: the smallest part of the declaration that raises the signal, made anonymous
  mechanically:
  - names renamed (`Object A`, `action a1`, `property p1`);
  - descriptions, strings, enum values, fixtures and numbers dropped;
  - expressions kept, with the renamed names.

Nothing else is in it: no source, no log line, no data, no free text.

- **A person sends it.** The command shows the whole file and asks for one confirmation at a
  terminal, as `--confirm-binding` does (ADR-0052 §7). An agent cannot export or send. The
  person sends it where the layer's maintainers take proposals.
- **Why mechanical.** The person exporting cannot be relied on to judge what is sensitive either.
  A rule that renames and drops everything leaves them nothing to judge but the result.
- **The limit.** A shape can still identify its source, for example a structure only one company
  has. The anonymizer is a guard against mistakes, not a guarantee. The person reads the file and
  may refuse to send it.

### 5. Generalizing happens upstream, and is counted
A layer's maintainers receive shapes from many uses. They generalize; the internal layer never
has to:
- **Same coordinate, two unrelated sources: promote.** That is ADR-0059 §1's test, now counted
  instead of judged. The maintainers write the unrelated-domain example, the failing test and the
  ADR, as ADR-0062 did by hand.
- **One source: a candidate.** It is kept with its local workaround documented, until a second one
  comes.
- **A domain shape** goes to the domain's maintainers the same way, and becomes a domain change if a
  second company needs it.

### 6. Nobody waits
- The internal repository pins the framework's version and the domain's (`builds_on`). Its
  workaround stays local, linked to the gap's coordinate.
- A release lists the coordinates it closes. When the pinned version is raised, `toprope gaps`
  reports each closed gap and the local workaround to remove.

## Consequences
- **New:**
  - the gap log;
  - `builds_on`;
  - `toprope gaps` and `toprope gaps export`;
  - catalog ids and `gap` marks;
  - the proxy's `around-gate` signals;
  - a "closes" list in release notes.
- **Built as an umbrella once accepted:**
  1. the gap log, with the `not-built`, `left-out` and `gap-error` signals;
  2. `builds_on`, `extends-domain` and `toprope gaps`;
  3. the export with its anonymizer, tested against a declaration with every kind of name, string
     and number in it;
  4. the proxy's signals and the release list.
- **Unchanged:** nothing is sent by Toprope, ever. A repository that never runs `toprope gaps
  export` sends nothing.
- **The rule-enforcement table in `AGENTS.md`** gains a row: "What leaves a repository as a
  proposal is a mechanically anonymous shape, sent by a person". It is enforced by the export
  command and its anonymizer test.

## Rejected
- **An agent in the internal repository files the gap upstream.** It sees one use, so it cannot
  generalize. Its words carry the company's concepts. And sending is an outward act that a person
  must take.
- **Telemetry sent automatically.** Company data would leave without a person deciding, and no
  company would run a tool that does that.
- **Folding the layers together** (the internal layer edits the framework or the domain directly).
  The forks drift apart, and the company's knowledge ends up in the shared layers.
- **Relying on people to notice and write it up.** That is how it works now, and it fails for the
  reasons in the Context.

## Open questions
The assistant's recommendation follows each question. The researcher decides.

1. **How small can a domain be before its shape identifies its source? Should the export refuse
   below a size?**
   - *Recommended:* do not measure the domain. Export in two levels:
     - **Coordinate only** (the default): the kind, the coordinate, the versions, the counts. It
       holds nothing of the company.
     - **Shape**: opt-in, and only when upstream asks for one to generalize a gap it is promoting.
   - *Why:*
     - A large domain's distinctive part identifies its source as well as a small domain does, so
       size is the wrong measure.
     - Promotion (§5) needs only coordinates. A shape is needed only to write the example, and by
       then the gap is known to be shared.
2. **Where do proposals go for a domain with no maintainer yet?**
   - *Recommended:* the framework's maintainers keep them, labelled with the domain's name, until
     the domain has a maintainer of its own.
   - *Why:*
     - At this size the same people keep the framework and its first domains, so one queue costs
       least.
     - A domain whose proposals go nowhere is a fork in all but name.
     - The label lets the queue move whole when a maintainer comes.
3. **Is a count of two unrelated sources enough to promote, or should the threshold depend on the
   kind of signal?**
   - *Recommended:* it depends on the kind.
     - **One source** for `not-built`, `left-out` and `gap-error`. The framework already names these
       as its own; a hit only moves them up the queue.
     - **Two unrelated sources** for `around-gate`, `local-patch` and `extends-domain`. These may be
       one company's habit. For the framework, "unrelated" means another organization in another
       domain. For a domain, it means another organization in the same domain.
   - *Why:* ADR-0059 §1's test is about telling the general from the particular. A gap the framework
     already declares needs no test; a workaround does.
