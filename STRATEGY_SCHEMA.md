# Declarative strategy schema

Strategy version `mimir-strategy/1`. Use the private `GET /research/presets` endpoint or `vibe-trade research presets` for complete editable examples. Unknown fields, duplicate indicator IDs, unsupported indicator components, and invalid stop references are rejected. Monetary, ratio and threshold values are decimal strings. Indicator periods are JSON integers from 2 through 250. The schema has no executable code, imports, expressions, callbacks, network operations or custom indicator functions.

```json
{
  "version": "mimir-strategy/1",
  "name": "example-trend",
  "decision_timeframe": "1m",
  "side": "buy",
  "session": "london",
  "indicators": [
    {"id": "trend", "kind": "ema", "timeframe": "5m", "period": 20},
    {"id": "vol", "kind": "atr", "timeframe": "1m", "period": 14}
  ],
  "entry": [{"left": "close", "op": "cross_up", "right": {"indicator": "trend"}}],
  "exit": [{"left": "close", "op": "cross_down", "right": {"indicator": "trend"}}],
  "risk": {
    "sizing": "fractional", "amount": "0.01",
    "stop": "atr", "stop_indicator": "vol", "stop_distance": "2",
    "reward_to_risk": "2", "daily_loss_fraction": "0.03", "max_exposure_fraction": "2"
  }
}
```

| Field | Meaning |
| --- | --- |
| `name` | Short ASCII identifier containing letters, digits, underscores or hyphens. |
| `decision_timeframe` | One of `1m`, `5m`, `15m`, `30m`, `1H`, `4H`, `1D`. Indicators independently choose a timeframe from the same list. |
| `side` | `buy` for long or `sell` for short. One direction and one position at a time per run. Defaults to `buy`. |
| `session` | Entry filter at the observed decision quote. `all` (default), `london` (08:00–16:00), `london_after_open` (08:30–16:00), `new_york` (09:30–16:00), or `overlap` (intersection of London and New York). Named sessions use weekday local wall time and bundled IANA DST rules. There is no exchange holiday calendar or automatic session flattening. |
| `indicators` | Up to 20 definitions, each with an `id`, `kind` and `timeframe`. Parameters and warm-up are below. |
| `entry`, `exit` | Each holds up to 12 conditions combined with logical AND. Entry must have a condition. An empty exit uses only protection, risk exits or liquidation. |
| `risk` | Required sizing, protection, UTC daily loss and opening exposure settings. |

Each condition has `left`, `op` and `right`. An operand can be a signed decimal string such as `"0"`, a reference such as `{"indicator":"macd","component":"histogram"}`, or one of `close`, `previous_close` and `elapsed_bars`. Close values are midpoint decision candles. `elapsed_bars` counts completed decision observations after the entry event. The candle observed on the fill event does not count toward holding time. Available operators are `gt`, `gte`, `lt`, `lte`, `cross_up` and `cross_down`. Crosses compare consecutive **decision** snapshots, including repeated higher-timeframe values. Missing values fail a condition.

| Indicator | Definition and first available value |
| --- | --- |
| `sma`, `ema` | Arithmetic trailing mean or SMA-seeded EMA with α = 2/(N+1), after N completed candles. |
| `rsi` | Wilder averages of positive and negative close changes after N changes. Flat inputs give 50. |
| `atr` | Wilder true range after N true ranges, using a preceding close. |
| `adx` | Wilder smoothing of directional movement and DX, first after 2N candles. Equal moves select neither side. Zero directional movement gives DX 0. |
| `macd` | `value` is SMA-seeded fast EMA minus slow EMA. Parameters `fast`, `slow`, `signal` default to 12, 26, 9. `signal` and `histogram` appear after the signal EMA warm-up. |
| `bollinger` | Trailing mean and population variance over N closes, with `upper` and `lower` displaced by `deviations` standard deviations. Defaults to 2 deviations. |
| `high`, `low` | Highest midpoint high or lowest midpoint low of N preceding completed candles. Excludes the latest completed indicator candle, giving a causal breakout/structure reference. |
| `opening_high`, `opening_low` | London 08:00–08:30 midpoint range. Require all 30 completed one-minute candles and `timeframe: "1m"`. |

`period` defaults to 14 when relevant. Each frame uses UTC alignment. The first quote in a following bucket makes the prior candle observable without adding that quote to the prior candle. The first partial bucket is discarded. A missing UTC minute resets all candle, indicator and cross history. An equally timestamped later quote is a separate canonical event, but it cannot re-close a candle. No candle is synthesized for a missing minute. [Research framework](RESEARCH_FRAMEWORK.md)

## Risk fields

- `sizing` uses `fractional` (equity × `amount`, fraction up to 1) or `fixed` (account currency). Costs and quote-side pricing affect the planned size. Lot quantities round down to the broker step.
- `stop` uses `fixed` USD price distance, `atr` with `stop_distance` as a multiplier, or `structure` with `stop_distance` as a USD buffer beyond a previous rolling low for longs or high for shorts. ATR and structure require `stop_indicator`.
- `reward_to_risk` multiplies the decision stop distance to place the protective target. The realized ratio can differ because fills use subsequent quotes.
- `daily_loss_fraction` latches once event equity is at or below the previous UTC day's last observed equity × (1 − fraction). Starting cash anchors the first day. The strategy cancels entry remainders and schedules reductions at the next eligible quote when this gate triggers.
- `max_exposure_fraction` caps new gross notional relative to estimated equity, then rechecks the actual quote and execution price in the canonical ledger. Market moves on open positions can take exposure beyond that ratio. Risk sizing estimates are conditional on the decision quote, slippage model and fees. Actual gap losses can exceed the planned risk.
