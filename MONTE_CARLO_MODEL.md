# Monte Carlo model

Version `mimir-monte-carlo/1`. The Research dialog's **Monte Carlo risk** tab uses completed walk-forward fold-winner tests by default. The API, local CLI and mobile workspace run the same simulator. The execution model is a trade-ledger approximation built from canonical out-of-sample execution.

## Data and chronology

A completed experiment stores a development hash and each fold-test ledger hash. The simulator independently replays only successful baseline fold-winner tests and verifies each ledger hash. It verifies the pinned snapshot from local Parquet and evaluates only the requested fold-test ranges and earlier warm-up. The query reads the development document and does not read the reveal document. Reserved holdout trades, training trades, validation trades, alternate fixed-finalist diagnostics and stressed test trades are excluded. The source metadata records development rejection reasons, failed tests skipped, open positions omitted, and each included fold's bounds and ledger hash. Only closed trades become sample observations. Pooling fold winners evaluates the walk-forward selection procedure and may mix parameter sets.

Each sample contains segment, causal regime at first fill, entry VWAP, canonical gross P&L per underlying unit in USD, planned risk per intended unit, worst marked unrealized loss per filled unit, spread proxy and paid financing per unit. Gross P&L is recorded before commissions and financing and already reflects the original quote-side execution and slippage. The simplified per-unit spread proxy averages the widths at the earliest fill and final exit. Delay scenarios value the signed quote-side change for each original fill at an additional one to five quote events, within the original scored segment. Missing forward observations make that delay scenario inadmissible. This delay is a counterfactual price effect, with original directions, lots and fill eligibility kept fixed.

The optional `synthetic` input is a labeled fixture for analytical checks, stress demonstrations and UI testing. Arbitrary imported return distributions cannot be marked genuine through the simulation request. The synthetic option requires `{"label":"synthetic","samples":[…]}`. Synthetic samples use fields `segment`, `regime`, `entry_usd`, `gross_usd`, `risk_usd`, `adverse_usd`, optional `spread_usd`, optional `financing_usd` and optional signed `delay_delta_usd` values. Prices and costs are decimal strings per underlying unit. Gross returns and delay deltas may be negative.

## Resampling methods

| Method | Statistical interpretation |
| --- | --- |
| `permutation` | Shuffles the same historical outcomes without replacement on each path. Requires horizon equal to sample size. Primarily measures sequence sensitivity under a fixed empirical set. Compounding, margin and stopping conditions can still change terminal equity. |
| `bootstrap` | IID sampling with replacement. Changes the per-path frequency of outcomes as well as their order. Ignores serial dependence. |
| `moving_block` | Draws contiguous blocks with replacement from all valid within-fold starting points. Never crosses segment boundaries and truncates the final block if needed. Every source segment must contain a complete block. |
| `stationary` | Starts uniformly, then restarts with probability 1/block length each step. When it does not restart, follows a segment's chronological successor with circular wrap within that segment. The wrap is a modeling assumption. |
| `regime` | At each step draws uniformly within the regime prescribed by the past observed label template, repeated when necessary. Labels are causal at original entry, with no forward inference about future states. Requires at least two known regimes and two observations in each. |

The default minimum is 30 closed trades. Short samples, missing regimes, invalid lookforward prices for delay, or unsuitable block lengths are rejected and archived when the source can be resolved. Thirty is a floor for this implementation and provides no evidence that plausible tail events are represented. The manifest reports empirical regime counts and the two chronological half-sample mean outcomes as descriptive nonstationarity diagnostics. These summaries and resampled results provide neither regime forecasts nor a test of stability.

## Request and bounded operation

```json
{
  "experiment_id": "replace-with-64-hex-walk-forward-experiment-id",
  "method": "stationary",
  "seed": 7,
  "paths": 10000,
  "horizon": 100,
  "block_length": 5,
  "min_trades": 30,
  "drawdowns": ["0.1", "0.25", "0.5"],
  "confidence": "0.95",
  "max_steps": 3000000,
  "scenarios": [
    {"name":"micro-1pct","balance":"500","sizing":"fractional","risk":"0.01",
     "compounding":true,"profile":"fictional-micro-usd","target":"750"},
    {"name":"micro-stress","balance":"500","sizing":"fractional","risk":"0.01",
     "profile":"fictional-micro-usd","target":"750",
     "stress":{"spread":"2","commission":"1.5","extra_slippage_usd":"0.05",
               "delay_events":1,"expectancy_drag_r":"0.1","loss_cluster":"0.4",
               "loss_gap_usd":"0.5","financing":"2"}}
  ]
}
```

Use 1,000–100,000 paths, 1–500 future trade opportunities, and up to 12 capital and sizing scenarios. The path × opportunity × scenario work must fit the user budget and the hard 30-million-step cap. The mobile form supplies a starting balance picker with USD 10, 50, 100, 500 and 1,000 or a custom amount. Its fractional defaults compare 0.25%, 0.5%, 1%, 2%, 3% and 5% as research scenarios. Zero risk is a valid control. Use `fixed` risk for an account-currency amount or `fractional` to multiply starting balance or current positive cash, based on `compounding`. Setting `depletion_floor` defines an account stopping level strictly below starting equity. Profiles can be fictional names or complete scenario objects with the Phase 2B schema. [Broker profile schema](BROKER_PROFILE_SCHEMA.md)

PCG64 with a seed sequence derived from the user seed and absolute chunk ordinal generates 1,000 paths per chunk. Scenarios share base draws for paired comparison. A separate deterministic stream handles explicit loss clustering. The manifest pins NumPy, engine, research and simulation code digests. Identical plans in the same archive reuse their content address and completed results. The private SQLite archive stores hashes for manifests, observations, summaries and compressed checkpoints. Each API batch commits up to five chunks atomically. Pause preserves the current batch. Progress counts paths per scenario. Restarting uses the same seed and offsets.

The bounded archive admits 40 simulations and 192 MiB in aggregate uncompressed path reservations. It stores only 25 or fewer equity checkpoints plus compact path outcomes. Final aggregation loads one scenario of path outputs at a time. The database lives in the private quote library as `monte-carlo.sqlite3`. The existing single-owner API perimeter and a single SQLite writer bound concurrent resource use. The normal research app retains individual canonical quote-ledger exports.

```sh
vibe-trade monte-carlo start simulation.json
vibe-trade monte-carlo run SIMULATION_ID
vibe-trade monte-carlo show SIMULATION_ID > simulation-result.json
```

Private routes include `POST /monte-carlo/start`, `POST /monte-carlo/step`, `POST /monte-carlo/pause`, `GET /monte-carlo/history`, and `GET /monte-carlo/{simulation_id}`. Step and pause accept `{"simulation_id":"…"}`. Use the same pinned completed walk-forward experiment and local quote snapshot to recreate an out-of-sample input elsewhere. Synthetic manifests include their fixture observations.

[Risk metrics and accounting assumptions](RISK_METRICS.md)
