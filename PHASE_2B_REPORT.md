# Phase 2B report

Base commit `3f00a9860ffdd5c43e0ac66166c21a121a068a01` on `phase-2a/xauusd-data-foundation`. Canonical engine version `mimir-quote-execution/1`.

## Historical data qualification

**BLOCKED — genuine XAUUSD bid/ask sample.** The environment's HTTP proxy returned CONNECT 403 for Dukascopy's official historical data and legal pages, the Dukascopy datafeed host, and HistData's download page. The endpoint HTTP status was unavailable. Official availability, coverage, precision and use or redistribution rights therefore remain unverified. No genuine quotes were downloaded. All execution fixtures are explicitly synthetic. Evaluate a permitted, operator-supplied paired quote export once source rights can be established. Venue quotes cannot establish Trading212 execution prices. [Data sources](DATA_SOURCES.md)

## Implementation and decisions

- The canonical Python engine uses Decimal accounting with explicit rounding, pinned quote snapshots and execution settings, and deterministic next-event matching. It supports gross long and short exposure, market, limit and stop orders, attached stop-loss and take-profit, partial fills and closes, cancellations, spread, slippage, per-fill fees, UTC financing, initial and pending margin, and maintenance liquidation.
- Quote timestamps and sequence define order eligibility. The engine rejects OHLC input, crossed and duplicate quotes, missing window endpoints, oversized jobs, excessive gaps and mismatched snapshot hashes. A pinned, verified tape cannot establish that the upstream venue captured every tick. Schedules remain the researcher's responsibility to generate without hindsight.
- Protective exits have precedence after cancellation, financing and margin checks. Exits and entries use executable sides, with the first eligible quote setting the post-gap price. Output includes provenance, synthetic classification, balances, open positions, pending orders and the normalized run manifest. [Execution model](EXECUTION_MODEL.md)
- Both supplied profiles are fictional. Account currency, contract size, minimums, leverage, margins and trading costs are configurable. Non-USD scenarios require explicit static conversion. No Trading212 specification is assumed. [Broker profile schema](BROKER_PROFILE_SCHEMA.md)
- Private API `GET /execution/profiles` and `POST /execution/run` use the existing single-user boundary and research request budget. The offline CLI offers the same model and ledger. Legacy replay and strategy paths keep their existing behavior. The app's existing Inter and JetBrains Mono families now use pinned local Fontsource assets to remove the build-time Google dependency. The font packages carry their own SIL OFL terms.
- The model uses fictional liquidity caps or unlimited liquidity per quote, fixed adverse price slippage, static currency conversion, UTC calendar-day financing, whole-account liquidation and no negative-balance protection. It assumes no verified queue positions, depth, venue trading schedule, dynamic conversion, broker-specific closeout or tiered financing. No real broker compatibility has been established.

## Independent accounting checks

The synthetic golden partial-long fixture starts at USD 100.00. Manually calculated gross realized P&L is USD 5.05, commissions USD 0.71 and financing USD 0.80, yielding USD 103.54. Tests also cover short spread and stop gaps, protection priority, cancellation, margin, liquidation including a gap deficit, and USD 10, 50, 100 and 1,000 balances under both fictional profiles. A future-price mutation changes the source hash while preserving the earlier ledger prefix. A follow-up request can replay the normalized manifest.

| Engine | Starting cash | Final cash | Explanation |
| --- | ---: | ---: | --- |
| Canonical Python quote engine | 1,000.00 | 1,005.39 | Next eligible bid/ask and explicit slippage, fees and financing |
| Legacy Python BacktestEngine | 1,000.00 | 1,010.00 | Bar prices and OHLC stop/target matching |
| Legacy Python SimulationEngine | 1,000.00 | 1,010.00 | Bar-price fills and its own cost model |
| Legacy TypeScript Playground | 1,000.00 | 1,006.9073 | Bar-based execution with the Playground's spread and fee assumptions |

These are separate deterministic treatments of the same labeled synthetic price scenario. Differences provide regression baselines for a later migration. The existing UI does not present legacy replay results as canonical.

## Validation

| Check | Result |
| --- | --- |
| Python locked environment | PASS — 102 tests, including 26 new execution cases. Phase 2A recorded 76. |
| TypeScript | PASS — 15 tests, including the legacy comparison fixture. |
| Chromium script sandbox | PASS — 1 test. |
| Legacy replay profile | PASS — 60,000 bars and 400 archived orders. Approximately 529 ms forward, 5 ms rewind and 461 ms alternate timeline. Retained heap roughly 24 MiB before, 45 MiB after forward and 53 MiB after alternate replay. Local measurement. |
| Next.js production build | PASS after replacing the remote fonts. The first attempt failed at JetBrains Mono stylesheet resolution. |
| Release-style Next.js static export | PASS via the CI entry point and `npm run export` after declaring the entry point’s missing `cross-env` dependency. Verified both font notices in the exported bundle. |
| Private HTTPS staging in Chromium | PASS — authenticated iPhone-size viewports, imported synthetic XAUUSD chart, and existing replay. |
| Python wheel and source distribution | PASS — built both locally and verified that the wheel includes the engine, static frontend and font notices. Installed-wheel profile command passed with a writable temporary configuration directory. The sandbox blocks writes to the default home configuration directory. |
| Hosted CI | PASS — API, web and Linux WebKit jobs succeeded for implementation commit `c8882d3ec325b5699c5931ba0613522041f8893c`. The web job runs both production build modes. WebKit checks the sandbox and private HTTPS mobile staging. [Development checks](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46504206100) |
| Physical iPhone Safari | UNVERIFIED — a physical device was unavailable. |

## Remaining gates

Obtain a rights-cleared genuine paired quote tape and record its coverage, timestamp semantics, precision and gap observations before drawing market conclusions. Reconcile actual broker specifications and authorized sample statements separately from the fictional scenarios. Validate on a physical iPhone and resolve the repository license with the owner before redistribution. No license terms were assigned or changed for the project.
