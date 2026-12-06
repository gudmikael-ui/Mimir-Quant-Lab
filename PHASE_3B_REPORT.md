# Phase 3B report

Base `9cae6a543bcc549801bf7ffd2a5a8ef54b1c4504` from `phase-3a/backtesting-research-framework`. Experiment version `mimir-optimization/1`. The same canonical execution ledger supplies every financial result.

## Delivered

- Deterministic grids and seeded sampling without replacement. Parameter ranges, constraints, score objectives and compute budgets are versioned and pinned. Equivalent plans reuse their experiment, and equivalent execution tasks reuse verified cache entries.
- Rolling and anchored folds with chronological train, validation, test, purge, embargo and reserved holdout. Every segment begins flat with fresh cash. Only earlier quotes warm indicators. Selection exclusively uses training and validation. The local journal reserves holdout intervals and prevents repeated reveal across competing plans.
- Multi-objective validation scores, minimum sample gates, parameter stability and isolated-optimum detection. Fold-test and last chronological fixed-finalist outcomes can reject a development result without reranking it. Each output retains unsuccessful attempts and the limits of multiple testing on correlated data.
- Cost and event-delay stresses, parameter perturbations, London/New York/overlap scenarios, causal trend and volatility groups, and $10/$50/$100/$1,000 checks under both fictional profiles.
- Authenticated API, offline CLI and a mobile Research view for experiment configuration, progress, resumable cancellation, sensitivity heatmaps, in-sample/out-of-sample comparison, saved experiment comparison, export and explicit holdout reveal. Results prominently identify synthetic data. The existing single-backtest view is still available.

## Verified synthetic outcomes

The golden fixture starts at 101, closes three positions at 102 and stops one at 100 in each healthy fold. With one lot and no baseline costs, hand calculations give net P&L 2, expectancy 0.5, profit factor 3 and marked drawdown 1. The test checks these against both canonical fold-test ledgers. Mutating only a test fold to four losses leaves selection intact and fails out-of-sample consistency. Mutating only holdout prices, or introducing an unsuitable holdout-only gap, leaves canonical development histories unchanged and fails the relevant holdout check after reveal. A repeated reveal returns the recorded outcome, while a competing experiment with an overlapping revealed interval is blocked.

The Friday-to-Monday closure fixture confirms that ordinary missing-minute gaps clear warmed indicators and that a two-period five-minute indicator needs two new completed Monday candles. This protects causality but can make longer-frame hypotheses unevaluable with discontinuous venue data.

## Validation

| Check | Result |
| --- | --- |
| Locked Python suite | PASS — 135 tests, up from 124 in Phase 3A. The new cases cover split boundaries, seed/constraints, budgets, canonical accounting, cache reuse and mutation, cancel/resume, insufficient trades, isolated optima, irreversible reveal behavior, holdout and OOS mutations, cost and delay, causal regimes, closure resets and private auth. |
| TypeScript | PASS — 16 existing tests. |
| Chromium sandbox and legacy replay | PASS — 60,000 bars and 400 archived orders. Approximately 476 ms forward, 4 ms rewind and 364 ms for the alternate branch locally. Retained heap near 24 MiB before, 45 MiB after forward and 53 MiB after the branch. |
| Next.js production and static export builds | PASS — both. |
| Private HTTPS mobile staging | PASS — Chromium iPhone-size viewports, pause/resume, insufficient-sample outcome, sensitivity and export. Initial staging exposed a history ID serialization mismatch, fixed and covered by the private API test. |
| Offline CLI | PASS — create, run, export and return the same recorded holdout on repetition. |
| Targeted ESLint | PASS — changed frontend components, API client and staging test. |
| Hosted Actions | PASS — API, web and Linux WebKit jobs on implementation commit `ec466f04f1388c5fe7cbaf90bfe19b5a800c3135`. Hosted web ran both builds. Linux WebKit passed private HTTPS mobile optimization, pause, resume, sensitivity and export. [Development checks](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46543926691) |

Local bounded benchmark with 11,461 one-second synthetic quotes, two candidates and two folds. The cold run completed 42 jobs in 1.24 s. The equivalent rerun reused all 42 tasks and took 0.32 s. Process peak RSS during import, cold and warm runs was about 135 MiB. The compact experiment result was about 60 KiB. These are observations for this fixture and machine.

## Open gates and limitations

- Genuine XAUUSD coverage, precision and rights remain unverified. Phase 2B recorded proxy CONNECT 403 for Dukascopy's official sources and HistData. Phase 3B used explicitly labeled synthetic input. Synthetic profitability figures validate arithmetic only. [Data source qualification](DATA_SOURCES.md)
- Trading212 agreement, product details and executable quotes remain unverified. Position sizing, quote costs, margin, financing and liquidation are fictional research conditions. Sessions and regimes are time and price classifications without a verified venue calendar.
- The optimizer separates capital and exposure at boundaries and marks open positions without forced exit. It reports independent test segments. Its relative ranks and sample thresholds provide diagnostics without a multiple-testing correction.
- The local holdout journal controls one dataset identity and archive. A user with direct market data access or a distinct archive can inspect the same period. Use an independent data custodian for stronger holdout isolation.
- Physical iPhone testing and repository licensing remain open. No license was assigned or changed. Monte Carlo, autonomous agents, paid APIs and live trading are outside this phase.

[Optimization model](OPTIMIZATION_MODEL.md) · [Validation protocol](VALIDATION_PROTOCOL.md)
