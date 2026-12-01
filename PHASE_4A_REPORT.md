# Phase 4A report

Base `aa33b540860f9e33a973631f683a455455254180` from `phase-3b/walk-forward-optimization`. Simulation model `mimir-monte-carlo/1`.

## Delivered

- Deterministic trade permutation, IID bootstrap, moving-block, stationary and regime-conditioned resampling. The manifest distinguishes sequence risk under a fixed trade set from uncertainty under the empirical return distribution.
- Canonical fold-test ledgers are the default sample source. Replayed ledger hashes must match the completed development experiment. Training, validation and reserved holdout trades are excluded. Labeled synthetic fixtures support analytical tests and demonstrations.
- Capital survival and scenario comparisons use a clearly labeled, single-position ledger approximation. The model supports fixed or fractional sizing, compounding, lot and margin feasibility, liquidation and depletion, capital targets and the five requested starting balances plus custom amounts. Spread, fees, slippage, delay, expectancy, loss clustering, price gaps and financing can be stressed separately or together.
- Path summaries include capital depletion, liquidation, drawdown thresholds and distributions, terminal equity, loss VaR and Expected Shortfall, losing streaks, underwater duration, conditional recovery, target hits, Wilson intervals and Monte Carlo standard errors.
- The private API, offline CLI and mobile workspace use immutable manifests and content-addressed checkpoints. The mobile view offers risk controls, percentile fans, histograms, feasibility comparisons, progress, pause/resume and JSON export. Positive-risk scenarios with no feasible trades are explicitly rejected for sizing comparison.

## Verified checks on synthetic samples

The golden two-trade fixture uses a fixed 10-unit account-currency risk. An IID draw of two independent +10/−10 outcomes gives terminal equity 80, 100 and 120 with analytical probabilities 25%, 50% and 25%. The target at 120 has a 25% theoretical probability. The seeded run observed 238 hits in 1,000 paths, with a 95% Wilson interval of 21.26%–26.54%. The same two trades under permutation always finish at 100. Crossing the 9.5% drawdown threshold depends on order with 50% analytical probability. The seeded run observed 510 events in 1,000 paths, with a 95% Wilson interval of 47.90%–54.09%. The fixture also checks conditional recovery and censoring. Separate fixtures cover absorbing guaranteed loss, zero risk, a liquidation with positive cash, fractional compounding, and margin feasibility at 10, 50, 100, 500 and 1,000.

Moving blocks retain chronology within fold boundaries. Stationary blocks maintain continuation with seeded restarts and within-fold wrap. Regime conditioning retains the declared historical label template. Mutating future holdout prices left the closed-trade sample hash unchanged, and corrupting the separate reveal document had no effect on simulation admission.

## Validation

| Check | Result |
| --- | --- |
| Locked Python | PASS — 145 tests, up from 135 in Phase 3B. Includes analytical probability comparisons, seed repeatability, paired stresses, feasibility, serialization, cache reuse and corruption, failed sample archives, source isolation and auth. |
| TypeScript, Chromium sandbox and changed-file ESLint | PASS — 16 TypeScript tests and the Chromium sandbox check. |
| Legacy replay | PASS — 60,000 bars, 400 archived orders, roughly 453 ms forward and 346 ms for the alternate timeline. |
| Next.js production and static export | PASS — both build modes. |
| Private HTTPS mobile staging | PASS — Chromium iPhone-size viewports. Covered two sizing scenarios, pause at 5,000 paths, resume to 6,000, equity fan, terminal and drawdown distributions, warnings and export. |
| Offline CLI | PASS — created and ran 1,000 paths, then verified identical immutable retrieval via `show`. |
| Python release package | PASS — wheel and source distribution built. Confirmed the wheel contains the simulation engine, CLI and static UI. |
| Hosted GitHub Actions | PASS — API, web and Linux WebKit jobs succeeded on implementation commit `98763895332b5f52e264cb7a29602633d19b6a65`. Web ran both builds. WebKit passed the private HTTPS mobile simulation, pause/resume and export flow. [Development checks](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46551443160) |

A bounded local benchmark used 80 labeled synthetic observations, 100,000 stationary-bootstrap paths, 100 opportunities and one scenario. The full 10-million-step workload completed 20 atomic batches in about 2.48 s, with 0.002 s cached retrieval. Peak process RSS was about 100 MiB, and the compressed SQLite archive and journals used about 4.85 MiB. These figures describe this fixture and machine.

## Assumptions and open gates

- The simulator applies target broker margin and cost proxies to normalized canonical trade outcomes. It does not replay a synthetic quote market. Approximate margin, intra-trade lows, fill sizes and delayed prices cannot verify Trading212 rules or fills. [Risk metrics](RISK_METRICS.md)
- The holdout remains governed by Phase 3B's archive and provenance policy. Samples from successful test replays can still come from failed development experiments, which are flagged. Closed-trade sampling and discontinuous regimes can omit important risk.
- Conditional sampling intervals quantify the repeatability of estimates under the declared sample and model. Synthetic outcomes validate calculations and software behavior. Genuine XAUUSD qualification, Trading212 verification, physical iPhone Safari and repository licensing remain open. [Data sources](DATA_SOURCES.md)

[Monte Carlo model](MONTE_CARLO_MODEL.md) · [Risk metrics](RISK_METRICS.md)
