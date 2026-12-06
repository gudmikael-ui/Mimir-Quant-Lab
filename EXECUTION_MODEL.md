# Canonical quote execution model

Engine version `mimir-quote-execution/1`. The canonical output is an offline research ledger. The existing Playground, Python OHLC engines and browser strategy backtests retain their Phase 1 behavior and their own results.

## Data and time

The input is the immutable Phase 2A XAUUSD paired quote snapshot selected by **dataset ID and SHA-256**. The engine recalculates and verifies the canonical quote hash and count before running. Every row must have positive bid and ask, ask ≥ bid and a unique, ordered UTC-microsecond timestamp and sequence. The user supplies strictly ordered `start` and `end` timestamps. Both must occur on the tape and the range is inclusive. Any inter-quote interval above the profile threshold rejects the run, including a weekend or closure unless the operator explicitly chooses a larger bound. A gap guard cannot establish complete tick capture or market tradeability.

OHLC bars are unsuitable as execution input. The engine rejects missing bid/ask input, corrupted snapshots, out-of-window action keys and unsupported data. It never guesses an intrabar sequence or fills at a presumed stop, midpoint or target when the executable quote is unavailable. Larger admissible quote-to-quote price jumps are processed at the new quote. A timestamp tie uses the stored sequence, so a strictly later sequence is a later event.

Actions are declarative. They are read **after** the matching for the event identified by `at` and `sequence`. The first matching opportunity is the next quote event. Cancellation is also effective at the next event. An action on the final quote remains unexecuted and a queued cancellation is included in the output. Open positions are marked at the end and neither an artificial closing fill nor a future market event is inserted. A request preserves input order for actions attached to the same event.

Matching cannot inspect future prices. The request can still contain actions chosen by a researcher using future information. Produce schedules from genuinely point-in-time signals in downstream research. The engine accepts no user-supplied Python, strategies or callbacks.

## Priority, prices and quantities

At each new quote:

1. Apply queued cancellations in observation order.
2. Charge financing for UTC midnights crossed since the prior quote.
3. Mark open exposure and check liquidation.
4. Match attached stop-loss exits, then attached take-profits.
5. Match discretionary position reductions, then opening orders. Within each group, use submission order.
6. Check liquidation again after each fill. After matching, accept new actions keyed to the current quote.

Long positions open on the ask and close on the bid. Short positions open on the bid and close on the ask. The bid/ask spread is already present in those prices. Slippage moves buy prices up and sell prices down by the configured USD amount. A market order fills at the executable quote with that slippage. A stop becomes a market order when buy ask ≥ trigger or sell bid ≤ trigger and remains triggered even if the quote reverses while waiting. A limit is eligible when buy ask ≤ limit or sell bid ≥ limit. Slippage is capped at the limit for those fills, so an improvement through a gap can still fill.

Stop-losses and take-profits can be attached to an opening order through `stop_loss` and `take_profit`. Long protections inspect bid, short protections inspect ask. A stop-loss latches after a touch, and a take-profit obeys its limit and must still be eligible on later quotes for any remainder. A protection touch cancels any remainder of the corresponding opening order. Submit standalone protective orders by targeting an existing `reduce_position` with a stop or limit. Paired standalone orders are independent and close quantities are capped to the position. To modify an ordinary pending order, cancel it and submit a new ID.

Opening orders name their positions. Partial entries form FIFO tranches with exact fill prices. Opposing opening orders may coexist as gross exposures. Reduction orders explicitly name the opening order ID and can only offset the opposite side of that position. An oversized reduction cannot reverse the position. Flattening cancels any remainder of the opening order. A protective fill, a discretionary close and a regular opening fill share the per-quote capacity when it is configured. The cap is fictional scenario liquidity. It does not represent book depth, displayed liquidity, queue priority or broker fill probability. An uncapped quote assumes enough liquidity for eligible orders. Remainders persist until filled, cancelled or invalidated by a position closure, risk check or liquidation. There is no exchange order expiry or partial-filling priority by price.

## Account and risk

Prices are USD per underlying unit. Lots × contract size gives underlying units. Static `account_per_usd` multiplies USD notionals and profits into account currency. This factor is not an FX market model. The engine uses Decimal arithmetic with a fixed 80-digit context. Cash flows and account-level unrealized P&L round half-even to `currency_decimals`. Margin requirements and the incremental mark loss reserved for opening fills round up. Exact quantities and prices are serialized as decimal strings.

- Gross realized P&L for a long uses units × (exit − entry) × conversion. Short uses units × (entry − exit) × conversion. Each close consumes entry tranches FIFO and rounds the total P&L once. A commission is charged for each fill, including exits and liquidation. Commission = account-currency notional × basis points / 10,000 + fixed charge per fill.
- Balance = starting balance + booked gross realized P&L − booked commissions − booked financing. Equity adds rounded unrealized P&L at bid for longs and ask for shorts. Free margin = equity − open initial margin − pending reserve. There is no automatic deposit or negative-balance protection.
- Open initial margin is the sum over remaining tranches of rounded-up max(entry notional / leverage, entry notional × initial margin rate). Pending opening margin uses the higher of observed ask and stated entry price plus slippage, with an estimated single-fill fee. A fill recalculates margin at the actual price and includes all other reserves, the remainder reserve, the fill commission and an upward-rounded immediate mark loss. An unaffordable proposal cancels the pending remainder. Reserving margin does not debit cash. Reduction orders carry no opening reserve.
- Overnight financing is a nonnegative daily cost. For each open position, the engine applies the side's daily rate to the previous ask notional, rounds one night's fee and multiplies by the number of UTC midnights crossed. This models no holiday adjustment, triple charge, financing credit or venue-specific rollover time.
- Maintenance uses total gross open lots marked at current ask and the profile rate. When equity ≤ rounded-up maintenance, pending orders are cancelled and open positions close at current executable quotes with slippage and commission. Liquidation bypasses the fictional liquidity cap and locks the account for the remainder of the run. Gaps can create a deficit. This is a whole-account liquidation model and has no netting, order-by-order liquidation or broker protection guarantee.

The engine admits at most 2,000,000 snapshot records, verifies part-independent content in bounded batches, and executes at most 50,000 selected quotes, 200 actions, 512 simultaneously open tranches and 10,000 ledger entries. The API also applies the private perimeter's body, rate, concurrency and time budgets. Use a narrower verified snapshot or plan when a limit is exceeded.

## Integration and reproducibility

Private API: `GET /execution/profiles` and `POST /execution/run`. The POST body is the same JSON as the CLI spec, with a Phase 1 API bearer token in the HTTP header. Command line:

```sh
vibe-trade execution profiles
vibe-trade execution run spec.json > ledger.json
```

Use `vibe-trade market-data list` to obtain IDs and hashes. Example using the synthetic Phase 2A fixture after importing it with `--synthetic`:

```json
{
  "engine_version": "mimir-quote-execution/1",
  "dataset_id": "replace-with-24-hex-dataset-id",
  "snapshot_sha256": "replace-with-64-hex-snapshot-hash",
  "start": "2024-03-25T08:00:00Z",
  "end": "2024-03-25T08:05:00Z",
  "initial_balance": "50",
  "profile": "fictional-micro-usd",
  "actions": [
    {"action": "submit", "at": "2024-03-25T08:00:00Z", "sequence": 0, "order_id": "entry", "order_type": "market", "side": "buy", "lots": "0.01"}
  ]
}
```

A cancellation requires `action: "cancel"`, `at`, `order_id` and the observed sequence if nonzero. A submission requires `action: "submit"`, the observed key, ID, side, order type and lot quantity. Limit and stop submissions also need `price`. Position reductions set `reduce_position` to the opening order's ID.

Save the returned `manifest` as the next input spec to repeat the run. It contains the resolved profile and normalized UTC action timestamps along with the data pin and engine version. The settings SHA-256 hashes the canonical manifest and is a reproducibility identifier. It is not a signature or market-data attestation. Output includes source/venue/synthetic classification, quote count, transition ledger with account totals, and final positions, orders, balances and any still-queued cancellations. USD price fields indicate quote currency; cash fields use the profile account currency.

See [BROKER_PROFILE_SCHEMA.md](BROKER_PROFILE_SCHEMA.md) for field constraints and [PHASE_2B_REPORT.md](PHASE_2B_REPORT.md) for the legacy comparisons and validation.
