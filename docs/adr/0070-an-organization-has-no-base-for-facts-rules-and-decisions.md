# ADR-0070: An organization has no base for its facts, rules and decisions

- Link: P0 premise and the problem statement (`docs/problem.md`); it touches ④ shared language
  and ⑥ org productivity · Status: **accepted**, 2026-12-05 (the researcher: "다 추천대로 진행해주고 머지도 해도 돼"). Drafted by the assistant at the
  researcher's request: "이거 사실 큰 문제여서 탑루프의 문제정의 자체가 바뀐다 하더라도 이 개념들을
  먼저 클리어하게 셋업하고 가는 게 좋을 것 같아." The decisions marked **(decide)** are the
  researcher's; how each was decided is under it.
- Builds on: `docs/problem.md` ("decisions live in people's heads"), ADR-0063 (gap signals),
  ADR-0069 (policies on a shared domain). Changes no link or hypothesis by itself (§5).

## Context

`docs/problem.md` starts from one row of a table: when a rule changes, *what it changes* is
"unknown: nobody can say what is decided now". Toprope answers it from the side of **changing
and acting**: a rule change has a proposal, checks and an approval, and an agent acts only
through the gate.

The researcher has since watched the same gap from the side of **knowing**. The cases below are
observed, not measured, and written as anonymous patterns (no company, team or system names).

1. **Knowing the current state costs a week of meetings.** "May we delete this field from a
   shared log?" Several teams that write or read the log, their product owners, and, because the
   owners did not know the current state either, one engineer from each: about ten people, about
   a week, before anyone could say "that team reads it, so no".
2. **The decision was left outside any base.** The answer lived in a chat channel and in a pull
   request title. A map built from code, lineage and pull requests answered the next question
   about that field only once the chat channel was added as a source.
3. **A map answers only from the sources put into it.** What changed most in such a map, after it
   met a real company, was which sources to add (which code, which lineage, which chat channels)
   so that a question could be answered. It was found by trial and error.
4. **Two lenses on the same work do not meet.** Leaders and the business name logical units of
   work ("process conversion logs"). Engineers name what runs (a job class, a stream-processing
   app). Few records connect the two. How a logical unit maps onto running parts differs by
   company, is many-to-many, and was itself something someone had to decide.
5. **The units of work hardly change; their wiring does.** A catalogue of units of work defined
   before meeting a company needed almost no change. Which team does a unit, how much of it, and
   which task belongs to which unit differed by team. Products and workflows were combinations of
   those.

## Decision (proposed)

### 1. The problem, restated
*An organization has no base (a current state that can be read, compared and checked, as code has
`main`) for what exists, what is allowed, and what has been decided. So every decision first pays
for rebuilding that state through people, and its result is not left in a base for the next one.*

"Decisions live in people's heads" stays true. It is one consequence of this problem.

### 2. Terms
| Term | Meaning |
|---|---|
| **base** | the current state, readable, comparable and checkable |
| **facts** (a face of the base) | what exists, who owns it, what reads or writes what, each with its source and when it was checked |
| **rules** (a face of the base) | what is allowed and who must agree; Toprope's declarations |
| **decision** | a change to facts or rules, made from facts; recorded with its question, the facts used and as of when, who decided, and what it changed |
| **source** | where facts are read from (code, lineage, pull requests, chat channels, the platforms' own APIs). A question the base cannot answer names the source it lacked |
| **domain** | the units of work shared across companies, each unit's lifecycle, and the contracts between units |
| **binding** (company layer) | fills: roles to teams and people, actions to systems, observed facts to sources (across), and logical units to running parts (down). Many-to-many, per company, and each mapping is a decision |
| **assembly** (company layer) | which units a company combines into a workflow or a product; adds a unit when the domain lacks one (a domain change, and a gap signal, ADR-0063) |
| **policy** (company layer) | constraints that only narrow, stackable (ADR-0069) |

### 3. Three places the cost shows
| | Question | Cost today | Toprope today |
|---|---|---|---|
| **know** | what exists, who owns it, what is true now | meetings to find facts (cases 1, 3, 4) | not addressed |
| **decide** | what to decide from those facts, and whether it is kept | meetings, then deciding again (case 2) | rule changes only (proposal, checks, approval, commit) |
| **act** | does what runs follow what was decided | incidents; review from memory | the gate |

### 4. What is Toprope's, and what is not
The facts face is provided from outside this repository: a map of the organization that a host or
another tool keeps. Toprope does not define its structure. Toprope reads facts from it through
declared reads (ADR-0069 §3) and bindings, and keeps the rules face and the record of decisions on
rules. The record of decisions on facts, and the binding format, are drafted in later ADRs.

### 5. The claim chain
No link or hypothesis changes in this ADR.
- **(decide)** Whether the *know* cost becomes a claim with its own verdict, for example: "with
  the base, the time from a question to a recorded decision, and the number of people it needs,
  fall". Today it is not tested anywhere. The researcher is collecting cases (question, who had
  to be gathered, time from question to decision, where the result was left); the decision waits
  for about ten of them.
  - *Decided*: wait for about ten cases, as drafted; the question stays open in `docs/STATUS.md`.
- **(decide)** Whether `docs/problem.md` and the README lead with the restated problem (§1)
  instead of "decisions live in people's heads".
  - *Decided*: not yet. `docs/problem.md` points to the restatement, and the README keeps its
    current lead until the claim decision above, so the front page does not promise what is not
    tested.

## Consequences
- ADR-0069 (policies) is unaffected and goes ahead.
- Later ADRs, in order: binding and assembly (both axes of binding; a company's composition pins
  shared domain majors; a domain upgrade re-checks every company's layers), then decision records
  (the fields in §2; an unanswered question names its missing source; a lens mapping is recorded
  as a decision).
- Cases are recorded outside this repository. What reaches it is an anonymous pattern only.

## Rejected
- **Keep the problem at "decisions live in people's heads".** It explains *act* and part of
  *decide*, and says nothing about the week spent learning the current state, which the cases show
  is where most of the cost is.
- **Define the facts face inside Toprope.** A map of an organization is its own product, with its
  own structure and sources; Toprope needs only to read from one and to say which reads a rule
  depends on.
