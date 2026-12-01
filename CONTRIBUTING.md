# Contributing

Branching, merge methods, releases and project conventions are in [`AGENTS.md`](AGENTS.md).
It is the single source for both people and coding agents.

In short:
- Cut a branch from `develop` and open a PR with base `develop`.
- Normal PRs are squashed. Umbrella PRs and release PRs (`develop` → `main`) use a
  merge commit.
- Never push directly to `main` or `develop`.
- Name the claim-chain link your change serves.
- Update [`docs/STATUS.md`](docs/STATUS.md), or say why not in the PR description. CI checks it.

## Contributor agreement

Toprope is licensed under [Apache-2.0](LICENSE) (ADR-0065). A contribution from outside needs a
signed contributor license agreement (CLA) first. It lets the maintainer license the project,
including your contribution, under other terms later; you keep your copyright.

- **The agreement's text is not published yet.** Until it is, pull requests from outside are not
  merged. Open an issue instead, or ask the maintainer.
- **Once you have signed,** the maintainer adds your GitHub login to `.github/cla-signers.txt` in
  their own pull request. The `cla` check reads that file from the base branch, so a pull request
  cannot add its own author.
