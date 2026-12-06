# Phase 3A report

Base commit `bad05c1a8181fd17716e31013a078c9e47d78c4b` on `phase-2b/canonical-execution-engine`. Research version `mimir-research/1`, strategy schema `mimir-strategy/1`, execution contract `mimir-quote-execution/1`.

## Implemented

- Private, offline strategy research uses the canonical Python execution ledger and immutable Phase 2A quote snapshots. The strategy schema allowlists comparisons, indicators, session filters and risk settings. It accepts neither executable code nor user-supplied order actions.
- Streaming midpoint candles provide SMA, EMA, RSI, ATR, ADX, MACD, Bollinger Bands, previous rolling structure and the London opening range. Multi-timeframe conditions use only completed candles. Missing minutes reset warm-up without forward filling. The observed quote and completed candles drive a decision, and the next eligible quote drives execution.
- Seven preset research hypotheses cover EMA 20/50/100, EMA-RSI pullback, London opening range, ATR-filtered breakout and flat, timed long and timed short benchmarks. No profitability claim is made.
- Fixed fractional and fixed monetary risk support ATR, structure or fixed stops, configurable reward-to-risk, UTC daily loss gates, and gross opening exposure. Order sizing rounds down to the broker lot step. The canonical ledger rechecks actual fill margin and the configured opening exposure cap.
- Analytics reconcile realized and marked P&L, booked and total costs, drawdown, closed-position metrics, R, streaks, exposure and daily risk-adjusted ratios. Undefined ratios remain null. The CLI and API return matching content hashes. The CLI can archive by hash without overwriting an existing artifact.
- The mobile research workspace uses the existing private token. It displays canonical equity, drawdown, trades and metrics, highlights synthetic data and fictional profiles, and exports the manifest, trade ledger and full equity history. Existing Playground and legacy backtesting remain separate.

## Independent accounting checks

The synthetic golden ledger buys two lots at 102.25 and closes at its 105.00 limit. Hand-calculated gross P&L is 5.50, commission is 0.20 and net P&L is 5.30. Marked equity dips from 100.00 to 97.40 at entry, for 2.60 maximum drawdown. The emitted instructions reproduce the same ledger when run through the direct canonical execution entry point. Changing the final quote changes the dataset hash and the final result while preserving the earlier decisions, equity and ledger events. A short structure-stop reference fixture independently checks stop, target, size and booked P&L. These figures validate arithmetic on synthetic inputs.

## Validation

| Check | Status |
| --- | --- |
| Locked Python regression | PASS — 124 tests. Phase 2B had 102. New tests cover indicator reference values, London and New York DST timing, multi-timeframe causality, gaps, signed conditions, canonical parity, next-quote decisions and time exits, fixed and fractional sizing, USD 10/50/100/1,000 minimum eligibility, exposure at a gap, the daily loss gate, daily metric sampling, replay hashes, CLI archival and private API authentication. |
| TypeScript | PASS — 16 tests, up from 15. The new chart test checks that time-bucket downsampling preserves extrema and final equity. |
| Chromium script sandbox | PASS — existing generated-script capability and output sandbox regression. |
| Legacy replay | PASS — 60,000 bars and 400 archived orders. Local sample took 425 ms forward, 4 ms rewind and 328 ms for the alternate timeline. Retained heap was about 24 MiB before, 45 MiB after forward and 53 MiB after the alternate run. |
| Next.js production and release-style static builds | PASS — both build modes and static entry point. |
| Private HTTPS mobile staging | PASS — iPhone-size Chromium viewports, token isolation, synthetic quote selection, research run and export, and legacy CSV import/replay. The flat and long benchmark runs verified the empty state, open trade history, data gap warning and export. The first run exposed a token field off-screen on iPhone SE after adding the Research button. Moving the button restored the viewport layout. |
| Release packaging | PASS — Python wheel and source distribution built. The installed wheel exposed all seven research presets. |
| Targeted ESLint | New and research-specific files passed. Including TopBar reports the existing star-cache `set-state-in-effect` error, reproduced on unmodified Phase 2B. |
| Hosted GitHub Actions | PASS — API, web and Linux WebKit jobs succeeded for implementation commit `2a1dea081d3f8335b7a0353ef33542d3bc115fd6`. Web job covered both builds. WebKit ran the authenticated mobile research, export and legacy-replay flow. [Development checks](https://github.com/gudmikael-ui/Mimir-Quant-Lab/actions/runs/46519405333) |
| Physical iPhone Safari | OPEN — browser emulation does not verify a physical device. |

The local 50,000-quote synthetic flat benchmark ingested in approximately 0.86 seconds and ran in 0.75 seconds. The compact result was 6.34 MiB. Process peak RSS for the combined import and run was about 206 MiB. This example measures a flat strategy on this machine and does not bound all profiles or the browser heap.

## Modeling assumptions and open gates

- The tape models one XAUUSD quote venue at a time with fictional account profiles. Spreads, gaps, financing, slippage, modeled liquidity and costs follow the canonical engine. Trading212 product, financing, margin and fill specifications remain unverified. No broker connections were used.
- Genuine historical XAUUSD qualification remains open. Phase 2B recorded proxy CONNECT 403 for official Dukascopy and HistData sources. This phase used labeled synthetic fixtures and did not acquire vendor data. Rights, coverage, precision and timestamp semantics need validation before market inference. [Data sources](DATA_SOURCES.md)
- A missing minute conservatively resets all indicator histories. This can suppress higher-timeframe signals across ordinary venue closures. Metrics use sampled event marks, estimated risk, and observed near-midnight calendar-day equity for ratios. Loss and exposure thresholds cannot guarantee a fill through a gap. The synthetic fixtures validate calculation and timing.
- Results are content-addressed and replayable from an immutable input snapshot. Server responses are stateless and the optional archive protects against application overwrite. Operators govern out-of-band file edits, retention and permissions. Open positions remain marked at the end.
- Physical iPhone validation and repository licensing remain open. No license terms changed. No parameter optimization, Monte Carlo, autonomous agents, paid APIs or live trading were introduced.

[Strategy specification](STRATEGY_SCHEMA.md) · [Research framework and metrics](RESEARCH_FRAMEWORK.md) · [Canonical execution model](EXECUTION_MODEL.md)
