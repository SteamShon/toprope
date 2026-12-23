# ADR-0072: Decisions are recorded where the base is

- Link: ④ shared language, ⑥ org productivity · Status: **accepted**, 2026-12-05 (the researcher: "다 추천대로 진행해주고 머지도 해도 돼"). Drafted by the
  assistant at the researcher's request, after ADR-0070 and ADR-0071. The decisions marked
  **(decide)** are the researcher's.
- Builds on: ADR-0041 (typed evidence on commits), ADR-0063 (gap signals, what leaves a
  repository), ADR-0070 (the term *decision*; cases 1 to 4), ADR-0071 (binding down). Changes no
  link or hypothesis.

## Context

ADR-0070 names a decision as "a change to facts or rules, made from facts; recorded with its
question, the facts used and as of when, who decided, and what it changed". Today:

- A **rule** decision is a commit: proposal, checks, a person's approval, and typed evidence
  (ADR-0041). It does not record the question it answered or the facts it used, and as of when.
- A decision on **facts** or on a **binding** ("that team reads this field, so we keep it";
  "this logical unit runs on these two jobs") is recorded nowhere Toprope can read. In ADR-0070's
  case 2 it was left in a chat channel and a pull request title, and the next question about the
  same field had to find it there.
- A question the base cannot answer fails silently: nobody learns which source was missing, so
  which sources to add is found by trial and error (ADR-0070, case 3).

## Decision

### 1. One record for every decision
A decision record holds:

| Field | Holds |
|---|---|
| `question` | what was asked, in the asker's words |
| `facts` | each fact used: its coordinate, its source, and as of when it was read |
| `decided_by` | the person, from the identity provider; an agent may only propose (as today) |
| `changes` | what it changed: a rule commit, a binding change (ADR-0071), or a fact in the organization's map, each by its id |
| `evidence` | pointers, as ADR-0041 types them, plus `discussion` (a chat thread, a pull request) |
| `recorded` | `when-made`, or `after` when it is captured later from where it was left |

A rule commit gains `question` and `facts`; the rest it has already. A binding change is always
a decision. A decision on a fact links to the fact by the map's id and does not copy it.

- **(decide)** Where decisions on facts are kept. *Recommended*: in Toprope's commit store, next
  to rule decisions, with the same append-only history and the same rule that only a person
  confirms. The organization's map links to them by id. Reason: what matters in the cases is that
  decisions accumulate in one place under one rule; the map is outside Toprope (ADR-0070 §4) and
  may be replaced. *Decided*: in the commit store, as recommended.

### 2. A decision left elsewhere can be captured after the fact
An agent may draft a record from a chat thread or a pull request, with `recorded: after` and the
link as `discussion` evidence. It stays `proposed` until a person confirms it, as every agent
write does today. This is how the decisions already left in chat and pull request titles enter the
base without a meeting.

### 3. A question the base cannot answer names the source it lacked
When a read (through MCP, ADR-0068) cannot answer because no source holds the fact, it says so
and writes a gap signal of a new kind, `missing-source`: the fact's coordinate, the kind of source
that would hold it when known (code, lineage, a chat channel, a platform API), and the time.
`toprope gaps report` counts them by coordinate and source kind, so which sources to add is read
from the log instead of found by trial and error.

- What leaves a repository stays as ADR-0063 §4 says: a coordinate or an anonymous shape, sent by a
  person. The question's text never leaves.
- **(decide)** Whether the question's text is kept in the local log. *Recommended*: yes, locally;
  it is the company's own record, and a source added later can be checked against the questions
  that asked for it. *Decided*: kept locally, as recommended.

### 4. A lens mapping is a decision
Each change to `runs_on` (ADR-0071 §2) is recorded as a decision with the facts it was made from,
so "which running parts carry this logical unit, and who said so" can be asked and answered.

## Consequences
- A read can answer "why is this so?" for a coordinate: the decisions that changed it, newest
  first, each with its question and its facts as of then. Built after §1.
- Implementation, in order: the record fields on commits (§1), binding decisions (§1, §4), capture
  after the fact (§2), `missing-source` (§3). Each in its own sub-PR, with tests that fail before
  it.
- Whether this lowers the cost of knowing is ADR-0070 §5's open decision; this ADR does not claim
  it.

## Rejected
- **A separate decision log beside the commit store.** Two histories with different rules for
  who may confirm would split what the cases show must accumulate in one place.
- **Copy the facts into the record.** The map is the facts' owner; a copy goes stale. The record
  keeps the coordinate, the source and as of when, which is what a later reader needs to judge it.
- **Infer missing sources from failed answers by a model.** It would guess; the read knows which
  fact it could not find, so it says so.
