# Phase 4B report

Base commit `ac8c960a53b7913ab59176d77a4af0ecb089e2f0` from `phase-4a/monte-carlo-risk`. Governance model `mimir-governance/1`.

## Implementation

- Added Balanced, Conservative, Aggressive and custom-weight scoring, with normalized components, an eligible-only Pareto front and deterministic tie-breaking. Every strategy is separately gated on sample size, drawdown, modeled depletion and liquidation, feasibility, OOS consistency, costs, and quote quality and qualification. Missing evidence blocks eligibility. Matching Phase 4A evidence uses conservative Wilson bounds.
- Return statistics derive from pinned canonical fold tests, honor full UTC dates and capital resets, and report daily geometric growth, observed weekly/monthly/annual returns, losing periods and dispersion. Quote-free flat days carry cash. Stale exposed closes invalidate returns. No extrapolated annual return is calculated.
- Portfolio analysis compares standalone strategies with an explicit cash benchmark and a same-snapshot joint replay. Canonical shared-account matches enforce gross XAUUSD limits, lot/fee/margin requirements and liquidation. Signal instructions come from isolated sleeves, so this is a scheduled-intent model without strategy feedback from one sleeve's execution to another. Correlation aligns observed UTC days, and the portfolio reports gross/net exposure and overlap with one underlying instrument.
- Added a causal regime router with an explicit no-trade branch, freeze-time validation and a separate OOS diagnostic. Independent prospective validation and joint probabilistic risk are still required to approve a switching policy or portfolio for paper testing.
- Registered definitions, ancestry, operator provenance, lifecycle decisions and evaluation reports use content addresses. Lifecycle approval requires eligible, exact, nonsynthetic evidence and the default governance thresholds. The paper-testing state has no connected execution service.
- Added private API and CLI entry points and the mobile leaderboard, evaluation profiles, transparent risk gates, lifecycle controls and portfolio export. Updated the roadmap for Phase 5A through 6B.

## Independent checks

Golden UTC equity 100 → 110 → 110 → 99 gives daily returns +10%, 0% and −10%, a compounded observed period return of −1%, and a daily geometric mean below zero. The second day is preserved when it has no activity and the account is flat. In the shared-margin fixture, two competing one-lot requests cannot both execute when only 10 currency units are available. The canonical ledger fills one and rejects the other. At 20 units both fill and are counted as overlapping exposure to the same asset. Lot and margin feasibility is separately replayed for the 10, 50, 100, 500 and 1,000 balances.

The synthetic promotion and risk gate tests prevent high returns or custom weights from overriding missing or failed mandatory evidence. Mutating the holdout reveal document leaves the evaluation byte-identical. Mutating future holdout prices on a separate dataset leaves measured earlier fold metrics unchanged. A mismatched or permutation-only simulation cannot replace required distribution-risk evidence.

## Validation

| Check | Result |
| --- | --- |
| Locked Python | PASS — 159 tests, up from Phase 4A's 145. Includes canonical ledger matching, return composition, cross-date correlation, shared margin, risk bounds, lifecycle, qualification, holdout isolation and small accounts. |
| TypeScript and browser sandbox | PASS — 16 TypeScript tests and Chromium script isolation. |
| Targeted ESLint | PASS — updated components, client and staging test. |
| Legacy replay | PASS — 60,000 bars and 400 archived orders. Local sample about 479 ms forward and 355 ms for the alternate timeline. |
| Production and static export | PASS — both Next.js builds. |
| Private HTTPS mobile staging | PASS — Chromium iPhone-size viewports, strategy registration, lifecycle event, custom-weight ranking, blocked synthetic gate and JSON export. The first run used an overly strict selector for the strategy menu; the final check scopes it to the candidate row. |
| Offline CLI and packaging | PASS — registration, canonical OOS replay, blocked eligibility and immutable retrieval. The wheel and source distribution built, and the wheel contains the registry, CLI and static app. |
| Hosted Actions | PASS — hosted API, web and Linux WebKit jobs succeeded on implementation commit `dc739d01b0cbec9dc8a291ff32e970b698bb0857`. The web job ran both production builds. WebKit passed the authenticated mobile registry, governance evaluation and export flow. [Development checks](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46622606665) |

## Open gates

- **Genuine XAUUSD qualification.** No rights-cleared historical source was established in this phase. Synthetic results validate software and arithmetic. The snapshot qualification entry point records an operator's dated evidence references without validating external rights claims. [Data sources](DATA_SOURCES.md)
- **Trading212 verification.** All broker settings used for validation were fictional. Joint execution does not establish actual broker conditions.
- **Physical iPhone Safari.** Emulation and Linux WebKit can check layout and browser behavior. A device test is still required.
- **Repository licensing.** Terms remain unresolved. No license terms were added or changed.
- **Portfolio approval.** Independent validation of routing, trusted freeze evidence and portfolio-level joint probabilistic risk remain open. No automatic promotion or trading service was added.

[Scoring model](STRATEGY_SCORING_MODEL.md) · [Portfolio model](PORTFOLIO_MODEL.md) · [Risk governance](RISK_GOVERNANCE.md) · [Roadmap](ROADMAP.md)
