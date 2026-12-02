# ADR-0067: M2 runs on a domain package the researcher builds, and a repository that depends on it

- Link: ③ works as built (the gate and the tools generated from the declarations are used for
  real), ① iterate safely (a change to a shared rule waits for every owner), ② model is right
  (observed) · Status: **proposed**, 2026-12-02. The researcher moved M2 from paper trading to the
  domain package they build at work. In their words: can what they made by hand be put in
  Toprope's declaration form, and can a repository take it as a dependency and get MCP and a UI
  from it ("결국 … 손으로 만든것들이 toprope 스펙 형태로 정리할수 있을지, 그리고 그대로 overlay에
  가져가서 디펜던시로, mcp랑 ui만들수 있을지가 m2일거 같고, 내가 회사에서 이 도메인 만들고 있으니
  제일 fresh하게 해볼수있고 의미도 있을거 같아"). Drafted by the assistant. The open questions
  below are the researcher's to answer before acceptance.
- Supersedes: ADR-0054's choice of domain (paper trading). Its rules on who seeds, freezing,
  the sealed key and the draw stay, unless this record's open questions change them.
- Amends: `docs/roadmap.md` (M2's domain) and `docs/experiments/M2-design.md`, once accepted.

## Context
- **ADR-0054** chose the researcher's paper trading, because no outside domain was available. It
  built the setup (#261–#275), but M2 did not start. On 2026-12-01 the researcher moved M2 to a
  data domain with a partner; on 2026-12-02, to the domain package below.
- **The researcher builds a domain package at work.** It is a structured map of a business
  field: its components, the parameters several components must share, who owns what. It was
  made by hand, for companies that keep their own state in a private repository (an overlay)
  that depends on the package. It is private and paid (ADR-0065: domain packages live outside
  this repository).
- **What was tried on 2026-12-02, outside this repository:**
  - A generator turns the package's data into one Toprope declaration of how a shared
    parameter changes: proposed; every owner accepts (fan-out); one pull request per component;
    adopted only when every component runs it.
  - In its own CI, with Toprope `v0.3.1`, one parameter passes the harness (every seeded break
    caught) and TLC checks every reachable state.
  - TLC found three flaws on the way, which were fixed in the generated declaration.
  - From an overlay, the same generator builds a company's declaration (its teams, the values
    they run). Drift breaks an invariant at the start, and Toprope's gate ran the whole flow.
- **Why it fits M2.** The researcher is the domain's author and works in it every day, so the
  rules are fresh and the use is real (③). The package exists before Toprope: it tests whether
  Toprope can take a domain someone already built, the brownfield case the README calls primary.

## Decision (proposed)
1. **M2's domain is the researcher's domain package.**
   - The questions it answers:
     - **Expressible.** Can what the package holds be put in Toprope's declaration form? It must
       be generated from the package's data, not rewritten by hand.
     - **A dependency.** Can a repository that depends on the package get, from its own data:
       the declaration; the checks (harness, explorer, TLC); the gate over MCP; a UI generated
       from the declaration?
     - **Used for real (③).** Does that gate and UI hold in the researcher's daily work, for the
       weeks ADR-0054 set?
   - The data-mart domain of 2026-12-01 becomes a second domain (ADR-0059 §1), not M2's.
2. **Nothing of the package or the company enters this repository.** What enters:
   - the questions and their verdicts;
   - the gaps found, as gap coordinates (ADR-0063);
   - fixes, with examples in unrelated domains, as for ADR-0066.
3. **Human-only, as before.** The researcher writes the preregistration, the seeded problems,
   the held-out items and the verdict rules. An agent drafts rules or thresholds only when the
   researcher asks, marked `draft`.

## Open questions (for the researcher)
1. **② needs an expert who is not the builder (ADR-0030).** The researcher builds both the
   package and, with an agent, Toprope. Who judges ②, or does ② stay an observation, as in
   ADR-0054?
2. **The seeds.** ADR-0054's preregistered draw seeds problems into a declaration. Here the
   declarations are generated. Are the seeds placed in the package's data, in the overlay, or in
   the generator?
3. **The UI.** Toprope generates an authoring UI for its self domains (roadmap, M1). Is M2's UI
   that one, generated from the company's declaration, or one the package builds?
4. **ADR-0054's setup** (the paper-trading binding, the sealed held-out items): keep it unused,
   or retire it with this record?

## Consequences
- On acceptance:
  - `docs/roadmap.md` and `docs/experiments/M2-design.md` are rewritten for the new domain;
  - STATUS's M2 rows are updated;
  - the claim-status table stays as it is.
- The fixes this domain needs land as ordinary PRs, with unrelated examples (#311–#321 are the
  first).
- The researcher's preregistration comes before any M2 run, as before.
