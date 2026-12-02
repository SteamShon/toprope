# ADR-0067: M2 runs on a domain package the researcher builds, and a repository that depends on it

- Link: ③ works as built (the gate and the tools generated from the declarations are used for
  real), ① iterate safely (a change to a shared rule waits for every owner), ② model is right
  (judged by people in the company) · Status: **accepted**, 2026-12-02, decided by SteamShon ("이대로 가자"). The researcher moved M2 from paper trading to the
  domain package they build at work. In their words: can what they made by hand be put in
  Toprope's declaration form, and can a repository take it as a dependency and get MCP and a UI
  from it ("결국 … 손으로 만든것들이 toprope 스펙 형태로 정리할수 있을지, 그리고 그대로 overlay에
  가져가서 디펜던시로, mcp랑 ui만들수 있을지가 m2일거 같고, 내가 회사에서 이 도메인 만들고 있으니
  제일 fresh하게 해볼수있고 의미도 있을거 같아"). Drafted by the assistant; the researcher answered each
  open question (below).
- Supersedes: ADR-0054's choice of domain (paper trading), and its "② only observed". Its rules on
  freezing, the sealed key and the preregistered draw stay.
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

## Decision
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

## Answered (2026-12-02)
- **② is judged by people inside the company, through an evaluation of questions and answers.**
  The researcher does not judge it; they are still learning the company's policies and systems
  ("나도 아직 회사 내부의 정책이나 시스템을 이해를 못해서 내가 안 할 거고 회사 내부의 챗봇으로 해서
  Q&A를 쌓을 거야. 정답은 사람이 판정하게 할 거고. 그걸 이밸류에이션으로 돌릴 거고").
  - The company's internal chatbot answers questions from the package and the overlay.
  - The questions and answers are kept.
  - People who know the answer judge each one; their judgment is the label.
  - The labelled set is run as an evaluation.

  This meets ADR-0030: the judges are not the builder. The questions, answers and labels stay in
  the company, as any held-out set does (human-only). This repository records only the protocol
  and the scores.
- **ADR-0054's setup stays as it is**, unused ("그냥 놔둬도 될 것 같아").

- **The seeds go into the generation's sources, mostly the overlay.**
  - A seeded problem is a change request the checks must catch.
  - Most are edits to a company overlay, where real incidents start. Examples: one system's value
    changed alone (drift); a system's owning team removed or wrong; a value changed without every
    team's acceptance.
  - Some are edits to the package's data. Examples: a domain no role owns; a component missing
    from a rule key it uses.
  - None goes into the generator: that would test Toprope's code, not the domain.
  - The preregistered draw picks them (ADR-0054), and a person writes them.
- **The UI is one Toprope generates from the company's declaration.**
  - M2 asks whether a dependent repository gets a UI from the declaration. A UI the package
    builds would test the package, not Toprope.
  - Toprope has none yet, so M0b's first slice is built for M2: a general UI over the gate
    (`toprope-server`). It shows the objects and their states, the actions an actor may take and
    why one is refused, and takes proposals, acceptances and merges.
  - Views that only make sense in the package's field (maps, cards) stay the package's.
  - Its scope is a separate ADR.

## Consequences
- Next:
  - `docs/roadmap.md` and `docs/experiments/M2-design.md` are rewritten for the new domain;
  - an ADR scopes the UI's first slice;
  - STATUS's M2 rows are updated (this PR);
  - the claim-status table stays as it is.
- The fixes this domain needs land as ordinary PRs, with unrelated examples (#311–#321 are the
  first).
- The researcher's preregistration comes before any M2 run, as before.
