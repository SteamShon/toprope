# ADR-0078: A fan-out over an object that is not recorded

- Link: ③ works as built (a run does what its declaration says, or says that it did not); it also bears on ② (what the explorer and TLC
  can find) · Status: **accepted**, 2026-12-30. Drafted by the assistant at the researcher's request ("for_each ADR 초안 써줘"). The
  researcher decided the two open points as recommended ("ㅇㅋ", at the end). Built on 2026-12-30.
- Extends: ADR-0066 §3 (a step that fans out) and ADR-0077, first point (a quantifier refuses over an object the gate does not know). Builds
  on: ADR-0059 (reactions), ADR-0060 §2 (operations). Changes no link or hypothesis.

## Context

A step with `for_each` is taken once for each item of a list. When the list is a link to many (`target.stores`) and it names an object
that is not recorded here, the link drops that object. ADR-0077 made `all`, `any`, `count` with a predicate and `sum` refuse there. A
fan-out was left for its own decision.

**What happens today** (tried on the recall declaration; the recall names stores S-1, S-9 and S-2, and S-9 is not recorded):

| List | Result |
|---|---|
| A link to many: `target.stores` | S-1 and S-2 are pulled, every outcome is `ok`, and **S-9 is not mentioned** |
| The same in the harness and in TLC | no finding, no warning |
| Ids in a param: `params.stores` | S-1 is pulled, S-9 is refused (`not-found`), S-2 is never tried |
| The same run again, once S-9 is recorded: the link | S-9 is pulled, S-1 and S-2 not twice. But nothing told anyone to run it again |
| The same run again, once S-9 is recorded: the param | **still refused.** The refusal is stored under the item's key, so this run never gets past S-9 |
| `referrers('stocked')` | a store that is not recorded cannot be seen at all: nothing here names it |
| A reaction whose `to` is a link to many | S-1 and S-2 are pulled. The command for S-9 is refused, and **no note of that is kept** |

The first row is the bad one. "The lot was pulled in every store" is what the run reports, and it is not so.

## Decision

### 1. The step stops before its first item
When the step is reached and its list names an object that is not recorded, or that is of another type than the link's, the step is refused
and no item is taken. The refusal names the objects and the fix: record them (`toprope-proxy --sync` where another system holds them), then
run it again with the same `run_id`.
- It holds for a link and for ids written out (a param, a list in the expression), where those name objects: `item` is the step's target,
  or the param is a `ref`. A list may also hold plain words, such as tags. (Found when it was built.)
- **Behind a proxy, an action that calls the server reads its object first,** which records it. For such an action an id written out that is not
  recorded yet is an item, as before, and the run stops at it if the server does not give it. An object that a link leaves out is still refused:
  before, it was skipped. (Found by the review.)
- A run called again after its list grew gives the outcomes of the items it took before, then the refusal. It takes no more.
- **The same run can go on.** The step is refused before any command is sent, so no refusal is stored under an item's key. A prototype of a few
  lines (thrown away) showed it: once S-9 is recorded, the same run pulls S-1, S-9 and S-2, each once.
- The list is read when the step is reached, as now, so an earlier step may record what a later one fans out over. The steps before it stay
  written, as at any stop: here the recall is approved and nothing is pulled yet.
- An empty list still passes the step, and a null list still refuses it.

### 2. The harness and TLC take it the same way
The explorer reads the list with the same code, so it takes the refusal too. The TLA+ export did not: its links
also dropped what is not in the world. It now refuses the step there too. Where
the examples themselves leave the object out, what the step does once it is there is not tried: the harness warns (`fan-out`), and TLC says
`checked in part`.

### 3. What `referrers()` cannot see is said, not checked
`docs/domain-schema.md` says that a fan-out over `referrers()` reaches the recorded objects only, and that a list kept elsewhere is to be synced
first. A warning at every such step would be false wherever the record is kept here, as in `examples/recall/`.

### 4. A reaction notes what it did not reach
A reaction comes after a change that is already made, so there is nothing left to refuse. It is taken as now (behind a proxy, also for an object
the action can read from the server), and what it did not reach is noted on the changed object, by type and not by id, as `ReactionUndecided` is (ADR-0077): who reads the note
may not read that object.

## Consequences

- **A run that passes today may stop.** It is one that left something out. The refusal says what, and how to go on.
- **One missing object holds up the others.** For a recall that is a real cost: S-1 and S-2 wait for S-9 to be recorded. See point 1.
- **How it is judged.** Each row of the table becomes a test that fails on today's code where that was wrong, and TLC and the interpreter must
  agree on it.

## Rejected

- **A warning, and go on as today.** The run would still end `ok`, and whatever reads only the status would take it for whole.
- **Refusing the operation before its first step.** An earlier step may record the objects.
- **Recording the missing object from its id.** Its state would be made up.
- **A choice in the declaration** (`missing: skip`). No domain has asked for it. It can be added later without changing the default.

## Not this

- **A run that an ordinary refusal stopped** (found on the way): an item refused by a rule keeps that refusal under its key, so the same run
  is refused again even after the reason is gone, and a new run may be refused at a step already done. The declaration can avoid it, but nothing
  warns of it. It is a question about every step, not only a fan-out, and is kept in STATUS.

## The two points, decided on 2026-12-30 as recommended

1. **When one object is not recorded, does the step stop before any item, or do the recorded ones first and then stop?** Before any item.
   - *Before any item (chosen).* It is the same rule as ADR-0077's, nothing is half done within the step, and the same run goes on after the fix.
   - *The recorded ones first, then stop and name the rest (not chosen).* Better where each item helps by itself, as in a recall. But a rule over the
     whole ("everywhere or nowhere") is then broken until someone acts, and how long that takes is not in the model.
2. **Is the reaction (§4) in the same work?** Yes. It is the same silence, and the note is small.
