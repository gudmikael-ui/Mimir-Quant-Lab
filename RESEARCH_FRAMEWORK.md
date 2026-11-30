# Deterministic strategy research

Use **Research** in the app's top bar after unlocking the private API. Select an imported XAUUSD snapshot, set the inclusive observed timestamps and balance, select a fictional profile and edit a preset or supply strategy JSON. The workspace shows event equity, drawdown, costs, performance and trade history. The JSON export includes the full canonical fill ledger, equity history and normalized manifest. Browser chart analysis, Playground and legacy backtests retain their existing model and labels.

The private authenticated API exposes `GET /research/presets` and `POST /research/run`. The CLI runs the same computation without the HTTP server.

```sh
vibe-trade market-data list
vibe-trade research presets
vibe-trade research run research.json --archive ./research-results > latest.json
```

The request contains `version: "mimir-research/1"`, `engine_version: "mimir-quote-execution/1"`, `dataset_id`, `snapshot_sha256`, `start`, `end`, `profile`, `initial_balance` and `strategy`. The version fields have defaults and appear in the normalized manifest. Endpoints must be observed UTC quote timestamps and start must precede end. The browser picks the current snapshot of each feed and pins its digest. The API and CLI can also use historical snapshots by hash. The profile can be a named fictional scenario or a complete research profile object. The strategy endpoint accepts no supplied execution instructions. [Strategy schema](STRATEGY_SCHEMA.md) · [Broker profile schema](BROKER_PROFILE_SCHEMA.md)

## Event order and modeling

1. Validate the pinned, paired XAUUSD snapshot using the canonical loader. Ingest no provider data during a run.
2. On each quote, advance the canonical ledger. This processes prior instructions, financing, liquidation, protection and order matching.
3. Record canonical marked equity. Review the UTC daily loss latch and publish indicators only for completed candles. A decision observes the current quote and the completed candle history.
4. Submit any generated cancellations, openings and reductions to the canonical ledger. They become eligible at the next quote. An order submitted at the final quote stays pending. End equity is marked with open positions intact.
5. Derive analytics solely from that ledger and canonical event marks. The runner generates order quantities and prices and never recalculates fills or balances.

EMA trend, EMA-RSI pullback, London opening range, ATR-filtered rolling breakout, flat, long and short timed strategies are unvalidated research hypotheses. The London preset can consider entry after 08:30 when a completed decision candle closes above its completed opening range. The ATR breakout preset uses ATR as a volatility filter and protective distance. Market structure is the previous rolling high/low with no hindsight-confirmed pivots.

Missing minute buckets reset warm-up and suppress signals until required inputs recover. This strict continuity policy can preclude higher-frame signals across regular venue closures, especially daily candles. The broker quote-gap guard may reject the window entirely, even if the closure is expected. A venue calendar and genuine coverage measurements are open work. Results expose the number of missing minute buckets and events in the selected window in the stream. Marketable fills may occur beyond the session window because entry is filtered at decision time and matching occurs on the next eligible quote.

Execution inherits exact decimal settlement, fictional quote-level liquidity and financing convention, initial margin, and whole-account liquidation from Phase 2B. The research profile's exposure check applies to new fills. Estimated fixed or fractional risk uses decision prices, two-sided slippage, estimated commissions and a settlement buffer. Partial fills can add commission events. The actual book may lose more than the planned risk on gaps, additional fees or financing. Daily thresholds are sampled at quote events and reductions execute on subsequent quotes. They are not guarantees on realized loss. [Execution model](EXECUTION_MODEL.md)

## Metric definitions

| Metric | Method |
| --- | --- |
| Net marked and booked P&L | Final marked equity or final cash, respectively, less starting cash. |
| Gross marked and realized P&L | Canonical realized P&L plus final unrealized P&L, or canonical realized P&L alone. |
| Drawdown | Starting equity establishes the first peak. Post-match event equity updates the running peak. Both maximum cash and proportional drawdown are exported. An insolvent gap can exceed 100% drawdown. |
| Win rate, expectancy, profit factor | Closed positions grouped by opening ID. P&L includes entry and exit commissions and position financing. Break-even counts in the win-rate and expectancy denominators. Profit factor is total positive net / absolute total negative net. No negative trades makes it undefined. |
| R and streaks | Closed net P&L divided by intended opening order risk, even on a partial fill. Mean R uses closed positions. Win/loss streaks follow close order. Break-even breaks both. |
| Exposure and costs | Time exposure holds the prior quote's gross notional until the next quote and divides exposed elapsed time by total elapsed time. Peak gross notional uses ask marks and account FX. Commission and financing are booked explicitly. Spread and slippage are reflected in execution prices. |
| Sharpe and Sortino | Use consecutive UTC calendar-day equity returns between eligible midnight boundary marks, zero risk-free rate and zero Sortino target. Annualization uses √365, sample standard deviation for Sharpe and downside RMS over all eligible returns for Sortino. A boundary uses the last quote strictly before midnight from that UTC day, within the profile gap threshold. Drop the first and last partial calendar days. Missing intervals, nonpositive equity, fewer than two returns or a zero applicable denominator give `null`. Do not fill gaps with zero returns. |

Open positions are shown in trade history but excluded from closed-trade statistics. Undefined ratios are JSON null. Chart display uses floating-point coordinates and downsampling with local extrema preserved. Exported financial values use exact decimal strings.

## Integrity and operating limits

The result pins the dataset SHA-256, normalized strategy and configuration SHA-256, canonical engine and research source SHA-256, bundled timezone database version and result SHA-256. The configuration hash includes the pinned dataset/window/profile and timezone database version. Hashes use sorted compact UTF-8 JSON with normalized decimal strings, except implementation hashes which hash the ordered constituent source file SHA-256 digests. The result hash covers the complete payload before its own field is added. A rerun on the same implementation and pinned input produces the same artifact. The API returns content-addressed results without a mutable results registry. The optional CLI archive atomically creates by hash, accepts identical existing content, and rejects altered existing files. Local filesystem permissions still govern out-of-band edits.

Research uses the existing single-owner token, body and request budgets, a 50,000-quote execution window, 2,000,000-quote verification limit, up to 200 emitted instructions and canonical ledger limits. The full export includes each selected quote's equity marks, so shorter windows reduce mobile payload size. The fixtures run offline without paid services or broker connectivity.
