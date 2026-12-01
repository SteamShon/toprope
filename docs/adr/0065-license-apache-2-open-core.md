# ADR-0065: Apache-2.0 for the core; what is built on it lives outside

- Link: none (enabler) · Status: **accepted**, 2026-12-01 · decided by: SteamShon ("아파치 2.0으로
  가자"). Supersedes ADR-0005's visibility and license parts; its language part stands.
- Drafted by the assistant at the researcher's instruction.

## Context
- ADR-0005 kept the repository private until M1's verdict, and chose a license (Apache-2.0
  proposed) before going public. The repository is public now, and it had no license, so all
  rights were reserved and no other repository could depend on it.
- Toprope's framework is meant to be the primitives others build on. Declarations, domain
  packages and hosted services are built on top of it, in other repositories (ADR-0063's layers).

## Decision
- **This repository is licensed under Apache-2.0** (`LICENSE`, `NOTICE`, `pyproject.toml`).
  - It is permissive, as MIT is: anyone may use, change and sell what they build with it.
  - It adds an explicit patent license from each contributor, which ends for anyone who sues over
    the code. Companies' legal teams expect this.
  - Section 6 leaves the name "Toprope" and its logos unlicensed.
- **The repository is public.**
- **What is built on the core lives outside this repository, under its owner's license.** That
  covers domain declarations and packages, bindings and hosted services. The core's examples stay
  in unrelated domains (as ADR-0062 and ADR-0064 already do), so nothing that belongs in such a
  package lands here.
- **Before the first outside contribution, a contributor agreement is set up.** Until then the
  maintainer is the only contributor.

## Consequences
- **Other repositories can depend on a release** (`toprope @ git+…@v0.2.0`), as the `package`
  check exercises.
- **Copyright headers in source files are not required by Apache-2.0**, and none are added.
- **Left for the maintainer:**
  - the contributor agreement (CLA or DCO);
  - a one-line trademark policy for the name.

## Rejected
- **MIT.** It has no patent grant and says nothing about the name. It is simpler, but those two
  matter for a core others build services on.
- **A source-available license (BSL, Elastic License) or AGPL**, to stop a host from offering the
  core as a service. That would cost adoption of the primitives, which is the point of opening
  them.
