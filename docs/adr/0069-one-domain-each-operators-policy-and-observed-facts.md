# ADR-0069: One domain, each operator's own policy on it, and facts a rule may trust

- Link: ④ shared language (one domain's words for every operator in it), ⑤ evolves (an
  operator's rule changes without touching the domain), ③ works as built (a rule reads facts that
  are current) · Status: **accepted**, 2026-12-05 · decided by: SteamShon (proposed 2026-12-04,
  drafted by the assistant at the researcher's request: "이 8개는 무조건 할 거고 … 운영이나 정책들만
  각자가 다르게 주입할 수 있는 게 꽤 중요하다고 생각하고 … 이게 탑로프의 핵심 가치에 꼭 포함이
  됐으면 좋겠어."). The researcher decided the open points on 2026-12-05: narrow-only (§2);
  policies stack the same way, one layer built first (§1); a hypothesis under ⑤, the PoC rerun a
  pilot without a verdict (§4); a stale fact refuses (§3); flow shapes through both a domain's
  optional stages and a company's assembly, which is the main one left open (§2a).
- Problem and terms: ADR-0070 (proposed) restates the problem this serves and names the company
  layer's other parts (binding, assembly).
- Amends: ADR-0026 §1 ("composition, never inheritance") for one case, a policy, which is not a
  domain. Extends: ADR-0059 §1 (a domain brings its tools), ADR-0062 (another system holds the
  record), ADR-0063 §2 (`builds_on`).

## Context

A PoC put a Toprope gate in front of an open-source paid-media agent's write path (umbrella
#335; no company content). It showed two gaps that the other seven depend on.

1. **The world and one operator's policies were one file.** The declaration holds what any
   agency's campaign is (its stages, a proposal, an approval, a recorded result) and what one
   agency decided (wait seven days after a change, raise only when pacing is above 90%, approve by
   rule within a client's step). A second agency must copy the whole file and edit it. The two
   copies then drift, and no check says which lines are the domain's.
   - ADR-0026 §1 decided that a domain never extends or overrides another.
   - ADR-0063 §2's `builds_on` names the domain an internal declaration builds on, and only
     *compares* the two. Nothing loads them together.

   The researcher's view of why B2B software fragments is this: the world of a domain is mostly
   the same across operators, and what differs is each one's policies. Each vendor then ships a
   product with its own hard-coded policies, and each operator picks the one closest to theirs.
   If an operator could put its own policies on a shared domain, and have the combination checked,
   one domain would serve them all.
2. **A rule read facts no declaration accounted for.** "Pacing above 90%" and "seven days since
   the last change" came from host code (`Observer`). The declaration could not say which read
   gives them, or how old a value may be before a rule must not trust it. ADR-0059 §1 says a
   domain brings its tools and records what they measured through a reply action; ADR-0062 reads
   a server's objects and records drift. Neither says how fresh a fact must be for a rule.

## Decision (proposed)

### 1. A policy is a file that builds on one domain, and is not a domain
```yaml
policy: northwind-agency
for: ad-ops@2                 # the domain and its major version (ADR-0063 §2's coordinate)
settings:                     # values for the knobs the domain declares (§2)
  auto_step_pct: 20
preconditions:                # added to the domain's actions, after the domain's own
  propose_budget_change:
    - id: let-it-settle
      check: params.daily_budget <= target.daily_budget or target.days_since_change >= 7
      reason: A raise waits a full weekly cycle after the last change.
invariants: []                # the operator's own, on the domain's objects
rules: []                     # outcome rules (ADR-0048): who must approve what
```
- A policy may **add** preconditions to the domain's actions, invariants on its objects, and
  outcome rules (approvals, `requires: human`). It may **not** add or remove objects, properties,
  stages, actions or matrix cells, and it may not edit or remove what the domain declares.
- `toprope` loads the domain, then the policy, into one declaration. Every surface (gate, MCP,
  shell, harness, TLC) sees the combination. A refusal names its layer
  (`policy:northwind-agency/let-it-settle`), so a person knows whom to ask.
- A policy is versioned, reviewed and change-checked like a declaration (ADR-0009). Its change
  report lists the domain version it was checked against.
- **Policies stack, by the same rule.** An agency's policy, then a client's, each `for:` the
  layer below. Every layer only narrows, so stacked preconditions, invariants and approvals join
  with AND, in any order, and the domain's guarantees still hold. A layer narrows a setting's range
  and does not widen it; a value is a range of one. If the layers' ranges for a setting do not
  meet, loading fails and names the two layers. Order is used only to name the layer in a
  refusal. The first build loads one layer; the format and the loader take a list, so a second
  layer needs no format change. ("나중에는 정책들도 쌓을 수 있어야 … 조이기만 허용하는 식이 되면은
  동일한 형태로 관리 가능할 것 같아.")

### 2. Only the domain opens a way to loosen: settings
Adding preconditions, invariants and approvals only **narrows**: it removes moves and never adds
one. A narrowed declaration reaches no state the domain could not, so every invariant the domain's
checks proved still holds under any such policy. What a narrowing policy can break is that flows
end: the harness checks that (gap 5 of #335) on the combination.

Some policies loosen: "approve by rule within the client's step" removes a person from the path.
The draft allows loosening only through **settings the domain declares**:
```yaml
settings:
  auto_step_pct: {type: integer, min: 0, max: 50, default: 0,
                  says: "A budget change within this percent is approved by rule; 0 turns it off."}
```
The domain's own rules read `settings.<name>`. Its harness explores every setting at its bounds and
boundaries (ADR-0061 §1), so the domain's guarantees hold for every value a policy may set. A
policy sets values in the declared range, and nothing else.

- **Decided: narrow-only plus declared settings.** A policy adds no loosening rule of its own;
  what an operator needs to loosen and the domain does not open is a gap signal to the domain's
  owner (ADR-0063).

### 2a. When operators run the work in a different shape
Operators differ not only in limits but in steps: one reviews before it runs, another does not.
Both ways are supported, and which carries most cases is left to the cases:
- **An optional stage the domain declares**, turned on by a setting
  (`settings.<name>: {type: boolean}`); the domain's harness explores it on and off.
- **A company's assembly** of shared units into its workflow (a composition, ADR-0026), which
  adds a unit when the domain lacks one. That unit is a domain change and a gap signal; it does
  not live in a policy. Binding and assembly are drafted in their own ADR (ADR-0070 §2).
- Each difference met (the PoC rerun's first) is classified as a setting, a precondition, an
  approval, an optional stage, an assembly, or a new unit, and the classification is kept with
  the run. A later ADR decides which way is the main one from those counts.

### 3. An observed fact says where it comes from and how long it holds
```yaml
properties:
  pacing_pct: {type: integer, observed: {by: read_pacing, fresh_for: 1h}}
```
- `observed.by` names the action that records it: a `system` action the host takes with
  `Execution.record` (#336), a kernel service's reply (ADR-0028), or the proxy's sync (ADR-0062).
  The recorded event stamps when the value was read.
- A precondition or rule that reads an observed property whose value is older than `fresh_for`
  refuses (`stale`), with the fix "record it again with `<by>`". A value never recorded is stale.
  Decided: refuse, not warn. An agent ignores a warning, and acting on an old value was the PoC's
  worst risk.
- The harness explores each observed property fresh and stale (a virtual clock, as for timers),
  so a rule that would act on an old value is caught.
- Which read gives the value (a query, an API call) stays the host's or the tool's, as ADR-0059 §1
  decided. The declaration says *that* it is read, *by what*, and *how fresh*.

### 4. What the claim chain says
No link changes. The README and the charter gain one sentence under "Who it is for" and in the
design: *a domain is shared, and each operator puts its own policies on it; Toprope checks the
combination.*
- **Decided: a hypothesis under ⑤, H-Layer:** *"An operator's rule changes cost only its
  policy's lines and their checks, and never break the domain's guarantees; most differences
  between operators fit in settings, policies and assembly, without changing the domain."*
  Weakened if operators' differences mostly need domain changes, or a policy change breaks a
  guarantee the domain's checks proved. The PoC measured one such change (two lines, 495 tests
  re-run in 2.6 s). The PoC rerun is a pilot and gives no verdict: one domain, operators drawn
  from public sources, written by this project. A verdict needs a domain shared by operators who
  are not its builder.

## Consequences
- The PoC splits into one ad-ops domain and two agencies' policies, and its scenarios run against
  each combination. That is the check that this decision works (umbrella #335's last step).
- A domain package (ADR-0067) becomes something several operators can depend on unchanged.
- `toprope-gaps` (ADR-0063): an addition in a policy is local by design and raises no
  `extends-domain` signal. An operator that needs a new object, stage or action still forks or
  asks the domain's owner, and that is the signal.
- TLC (ADR-0043) checks the combination, with settings as constants.

## Rejected
- **A policy as a second domain composed with the first (ADR-0026).** Composition wires handoffs
  between domains that each own their objects. A policy owns no objects; it constrains another's.
- **Policies in host code.** That is what the PoC had to do for observed facts, and what the
  open-source agent does for its few rules. The combination cannot be checked, and an operator
  cannot change a rule without a developer.
- **Free overrides of the domain's elements.** The domain's checks would then prove nothing about
  the combination.
