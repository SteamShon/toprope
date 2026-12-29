# ADR-0076: One question over a list, answered at the gate

- Link: ④ shared language (a question is asked in the declaration's own terms); it also bears on what the gate costs ·
  Status: **accepted**, 2026-12-29. Drafted by the assistant at the researcher's request ("업무에 맞춘 읽기 도구
  설계 시작하자"). The researcher decided the three open points as recommended ("어 추천대로", at the end).
- Builds on: ADR-0052 (`toprope-proxy`), ADR-0062 §1 (`sync`), ADR-0073 (read visibility), ADR-0075 (many calls in one
  request). Changes no link or hypothesis.

## Context

**Agents read whole lists to use a little of them.** From the transcripts of the gate-cost measurement (rounds 4 and 5, large
model, both prompt and gate alike):

| Task | What it needs | What it reads |
|---|---|---|
| What is the total budget of the active campaigns? | one number | all 40 campaigns, about 6,600 characters |
| Raise the Spring Search KR campaign that is running | one id | all 40 campaigns |
| Forty changes, one by one | the state of 40 campaigns | all 40 campaigns |
| Forty changes in one request (ADR-0075) | nothing | nothing (the small model still reads) |

So reads made for a task help questions and finding an object. They do not help bulk changes any more.

**What it could save, as an estimate.** Nothing was run for this. Answered in one short call, the first two tasks should
cost about what `one-change` does with a gate and no read: $0.011, or up to about $0.02 with a second call, against
$0.040 and $0.042. On a larger account the list grows and the short answer does not.

**It also removes a way to be wrong.** The agent adds 35 numbers itself today. It got them right in all 130 recorded runs
of that task, so the measurement shows no error that this would fix.

**A fault found on the way.** `--sync` calls the list tool once, with no arguments, and expects `items` or a bare list. Of a
server that answers in pages it reads the first page only. Tried with five products on three pages: an object on the
third, which the gate knew, was recorded as missing from the server, and two were never loaded.

## Decision

### 1. The binding says how the list is read, once
```yaml
sync:
  Campaign:
    list: list_campaigns
    id: campaign_id
    items: campaigns         # new: the field that holds the list (as now, `items` or a bare list without it)
    page: page               # new: the argument that takes the page number, from 1
    pages: pages             # new: the answer's field with the number of pages
    query: true              # new: also offer list_campaigns_query
```
- `--sync` reads every page too, which repairs the fault above. When a known object did not come, or rows moved,
  it reads the list again, three times at most, before it records anything. Only an object that two sure readings lack is missing.
  If rows kept moving, or the server says it holds more rows than came, it calls nothing missing, and the report names the type under
  `unsteady`. (For a list without pages only `total_count` counts there: a `total` that is money would silence it for good.)
- A list that says there is another page (`next_cursor`, `has_more`, `total_pages` and the like) is an error.
- `query` is off unless the binding says so, and a person confirms the binding as for any change.
- A server that pages by cursor or offset waits for one that needs it: `check` refuses `query` for a list tool with such an
  argument (known by its usual names: `cursor`, `offset`, `limit`, `max_results` and more), or one that needs another argument than the page. It also refuses `page` without `pages`.

### 2. The tool takes a question in the declaration's terms
```json
{"where": {"status": "active", "name": {"contains": "Spring Search KR"}}, "show": ["name", "status"]}
{"where": {"status": "active"}, "total": ["daily_budget"]}
```
- `where` takes the object type's declared properties: a value for equal, or one of `not`, `in`, `contains`, `at_least`,
  `at_most`. All of them must hold. `null` is a missing value, `contains` ignores upper and lower case, and the id is
  asked about under the server's name for it.
- `show` names the properties to return. The id always comes. Without it, all declared ones that the list gives.
- `total` returns the count and the sum of number properties, and no rows unless `show` is given too.
- Its schema and description come from the declaration: property names, types, enum values, descriptions. A name or type
  that does not fit is refused with its fix, and nothing is read.
- The list's own arguments (a server-side filter, a date) are not offered.

### 3. It reads the server now, and never answers with a part
- The proxy reads every page, filters, and answers. It does not answer from what the gate has recorded: that can be old.
- **If a page fails, or there are more than 100 pages or 60 seconds of them, it answers with an error, not a partial
  total.** At most 100 rows are returned; more is said as `more: 37`, and the count and sums always cover all.
- A row without a value for a property in `total` is counted in `without`, not taken as 0.
- **When the list moves under the read, it reads once more, and then gives an error.** (Changed while it was built: the first
  rule counted an id that came on two pages once and said `changed_while_read`. But where one row comes twice, another was
  missed, so the count was low.) The signs are an id on two pages, an empty page before the end, fewer pages than before, or the
  server's `total` falling, or above the rows that came. (Where the list has pages, `total` is a number of rows only if so many
  rows fill so many pages; it may be a sum of money.) An empty last page is accepted when a second reading is the same. `changed_while_read` now says only that the list grew while it was read.
- **What it cannot see:** a row that is removed from a page already read, while the number of pages stays and the server gives no
  `total`, or another row is added at the same time. The first row of the next page then moves back, and is missed without a sign.
- A row whose value is not of its declared kind, or lacks one that is not optional, is an error if the question uses that property. A time that is only shown comes as the server wrote it.

### 4. It decides nothing and records nothing
- It is a read, marked `readOnlyHint`, written to the audit log like one. It loads no object and records no drift: `--sync` does.
- It returns declared properties only. One the caller may not read (ADR-0073) cannot be shown, filtered on or summed,
  since a filter tells its value as surely as showing it.
- The server's own list tool stays as the binding has it. A person who wants only the question offered leaves it out of
  `tools`.

## Consequences

- **How it is judged.** Tests compare each answer with one computed from the same rows by a plain script, on random lists and
  questions, with pages that fail, repeat or move, and with a hidden property probed through `where` and `total`.
- **Then it is measured**, with the readings fixed first: on the question and the find-by-name task, `gate` with it costs at most
  half of `prompt`, with every answer right. By the cost of the fourth round that is about $2 for both models.
  Measured on 2026-12-29: 62% less than `prompt` (small model: 57%), 20 of 20 right ([results](../experiments/gate-cost-results.md)).
- The agent must learn a small question language. ADR-0075's one miss came from an agent that did the tool's work itself, so
  the measurement also counts how often agents still read the whole list.

## Rejected

- **Queries a person writes in advance** (`active_budget_total`). Each is the cheapest to call, but a person must foresee every
  question, and each adds a tool that every request pays for. They may come later as named questions.
- **An expression in the declaration's rule language.** It says more, but the agent must learn its syntax from text, while a JSON
  schema is checked before the call.
- **Answering from the gate's record.** Fast, and wrong as soon as someone works in the console.
- **Telling per object what is allowed now.** ADR-0075 made it cheap to ask by doing, and with a limit over objects such an answer
  is true only for the first of them.

## Not this

- **`sum` in rules** ("the total of today's raises stays under 5,000") is the next item, and a harder one: the harness and TLA+
  must follow it. This ADR adds only the sum of a read.
- **`toprope-server`** has no list tool at all: an agent there must know ids. The same question tool would fit, over the
  gate's own objects.

## The three points, decided on 2026-12-29 as recommended

1. **Agents compose the question, or people write each one?** Agents compose (§2).
2. **When a page cannot be read, an error or a partial answer that says so?** An error (§3). A total that is a
   little low looks right.
3. **Give `toprope-server` the same tool in the same work?** Not yet. Measure it in the proxy first.
