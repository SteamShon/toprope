# Recall: every team signs off, and work fans out

A product recall, in [`recall.domain.yaml`](recall.domain.yaml). It shows the two constructs of
ADR-0066:

- **Approvals from several roles.** `start_recall` waits for one person from quality and one from
  legal (`from_each`). Each approval but the last answers `pending` and changes nothing. A second
  quality lead does not count for legal. `close_recall` needs two quality leads
  (`count: 2, from_role: quality`). Any change to the recall resets the approvals.
- **A step that fans out.** `pull_from_shelves` takes `pull_lot` once for each store that stocked
  the lot (`for_each: "referrers('stocked')"`, `from: params.recall`). The set is read when the
  step is reached, and each store's command has its own key, so a resumed run pulls no store twice.

The cross invariant `closed-means-clear` holds: `close_recall` checks that every shelf is clear,
and the explorer finds no flow that closes a recall with the lot still on a shelf.

```sh
uv run toprope-harness --domain examples/recall/recall.domain.yaml            # model, execution, MCP
uv run toprope-harness --domain examples/recall/recall.domain.yaml --mutants  # every seeded break caught
```

The TLA+ export leaves `start_recall`, `close_recall` and `pull_from_shelves` out, and names them:
it does not model approvals or fan-out yet. `toprope gaps` lists the `left-out` signals.

The walk-through in [`tests/test_recall_example.py`](../../tests/test_recall_example.py) runs it on
the execution: quality signs off, a second quality lead is refused, legal's sign-off starts it;
the lot comes off both shelves; two quality leads close it.
