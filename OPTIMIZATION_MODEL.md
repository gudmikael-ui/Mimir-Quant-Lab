# Walk-forward optimization model

Version `mimir-optimization/1`. The private Research dialog offers **Walk-forward optimization** alongside the existing single backtest. Choose a pinned quote dataset, fictional profile and strategy, then edit the optimization plan before creating the experiment. Creation validates the full plan and reserves its holdout. Use **Run or resume experiment** to advance it. The offline CLI and authenticated API run the same model.

```sh
vibe-trade optimization start experiment.json
vibe-trade optimization run EXPERIMENT_ID
vibe-trade optimization show EXPERIMENT_ID > experiment-export.json
vibe-trade optimization holdout EXPERIMENT_ID > revealed-export.json
```

The exact JSON request combines a Phase 3A research manifest under `research` with the optimization fields below. The browser fills the research portion from the existing form. It accepts the JSON fields in this example in the optimization plan editor.

```json
{
  "windows": {
    "mode": "rolling", "train_minutes": 180, "validation_minutes": 90,
    "test_minutes": 90, "holdout_minutes": 90, "warmup_minutes": 120,
    "purge_minutes": 5, "embargo_minutes": 5, "folds": 2
  },
  "search": "grid",
  "dimensions": [
    {"path": "risk.stop_distance", "start": "1", "stop": "3", "step": "1"}
  ],
  "max_evaluations": 150,
  "max_quote_visits": 500000
}
```

| Field | Meaning |
| --- | --- |
| `search`, `seed`, `trials` | Grid enumerates at most 120 raw combinations. Random search takes up to 30 distinct raw draws without replacement using a SHA-256-seeded partial Fisher–Yates sequence. The seed is an unsigned 32-bit integer. Invalid draws are retained and are not replaced. |
| `dimensions` | Up to four inclusive decimal ranges. Each range has at most 30 values with an exact step. Allowed risk paths are `risk.amount`, `risk.stop_distance`, `risk.reward_to_risk`, `risk.daily_loss_fraction`, and `risk.max_exposure_fraction`. Indicator tuning uses `indicators.ID.period`, `.fast`, `.slow`, `.signal` or `.deviations` where the indicator uses that property. Periods require integer-valued parameters. |
| `constraints` | Optional array of up to eight cross-parameter comparisons. Each object has tuned paths `left`, `right` and `op` set to `lt`, `lte`, `gt` or `gte`. The validated strategy schema applies in addition to the constraints. |
| `max_evaluations`, `max_quote_visits` | Stop at plan admission if the conservative count exceeds the requested limits. The absolute maxima are 500 evaluations and three million scored and warm-up quote visits in the declared work model. The forecast includes a second regime pass for test and holdout. Tape verification and hashing have separate fixed bounds. |
| `score` | Defaults require five closed trades per required segment, profit factor ≥ 1, strictly positive net expectancy, max drawdown ≤ 25%, at least 50% fold consistency and stability and ≤ 50% stressed expectancy degradation. See validation for undefined and rejection behavior. |
| `stresses` | One to four named scenarios. Declare `spread`, `commission` and `slippage` multipliers (1–10), optional USD `extra_slippage_usd` (up to 25), and `delay` (0–20 additional quote events). Include a cost-changing scenario. Defaults include an adverse combined cost scenario and a two-event delay. |

Score keys are `min_trades`, `max_drawdown`, `min_profit_factor`, `min_positive_fraction`, `max_cost_degradation`, `min_parameter_stability` and `objectives`. Select two to five distinct objectives from net expectancy, profit factor, marked drawdown fraction, Sharpe and Sortino using their snake-case names. Default objectives are `expectancy`, `profit_factor`, and `max_drawdown_fraction`. The research schema supplies trade sizing and signal configuration. [Strategy schema](STRATEGY_SCHEMA.md)

## Ranking and diagnostics

Each candidate is evaluated on training, validation and the first declared validation cost stress in every fold. Train and validation must pass the same minimum trades, expectancy, profit factor, drawdown and liquidation checks. The stress must pass those checks and stay within acceptable expectancy deterioration. Undefined profit factor, including an all-winning sample with zero recorded losses, fails the gate. If an explicitly ranked risk-adjusted objective is undefined, the candidate cannot rank in that fold.

For each eligible candidate, compare its validation score component with other eligible candidates. A beat scores 1, a tie 0.5 and a loss 0, with lower drawdown preferred. Average over peers, then equally over objectives. An unopposed eligible candidate scores 0.5. Holdout and fold-test returns are excluded from these calculations. A single fold winner uses highest relative score and a stable hash tie-break. The final development finalist uses the best mean score across validation folds, with rejected folds scoring zero and minimum positive expectancy frequency and eligible-fold fraction. Winner counts and per-candidate fold eligibility describe parameter stability.

One-coordinate immediate neighbors provide a measured sensitivity surface. An optimum is flagged isolated when none of its sampled adjacent candidates both qualifies globally and attains 80% of its score. Absence of a sampled neighbor produces an undefined flag. Heatmaps display one dimension or a two-dimensional slice with selectors for additional dimensions. The mobile comparison table can place completed experiments next to one another. Relative scores depend on each experiment's competitor pool.

Fold tests evaluate each fold winner. The fixed multi-fold finalist is checked only in the last chronological test, after all selection inputs exist. The result is reused if they pick the same candidate. They can only reject. The fold winner also receives cost and delay scenarios, London/New York/overlap entry filters, up to two sampled parameter perturbations, and $10, $50, $100 and $1,000 feasibility checks with both fictional broker profiles. Spread stress widens quote sides symmetrically around midpoint. Commission and slippage are modified through the canonical profile. Delay defers research submissions and cancellations by observed quote events, with canonical protection and liquidation still active on each quote. Any delay queue left at a boundary is reported and discarded.

Regime diagnostics group closed positions by the class available at their first fill. A fixed causal classifier uses the last 20 completed one-minute midpoint candles. Mean intraminute range divided by the latest close of at least 0.1% is high volatility. A close-to-close move of at least ±0.2% is up or down, otherwise flat. A missing minute resets these estimates. Warm-up trades are reported separately. This is descriptive segmentation, with no regime-based parameter selection.

## Experiment lifecycle

The private API supports `POST /optimization/start`, `POST /optimization/step`, `POST /optimization/pause`, `POST /optimization/holdout`, `GET /optimization/history`, and `GET /optimization/{experiment_id}`. Action requests use `{"experiment_id":"…"}`. A step checkpoints up to eight evaluations in one transaction. A user cancellation stops after the current batch and preserves the checkpoint. Browser disconnects and CLI interruptions can resume from the last committed batch.

The normalized manifest includes the dataset pin, broker, strategy, split policy, stresses, constraints, seed, implementation digests, timezone DB version, candidates and budget. Equivalent grid plans normalize dimension and objective order and ignore the grid's unused seed and trial count. Invalid, distinct and duplicate configurations are all accounted for. SQLite stores immutable completed development and holdout documents with hashes. Task results are shared by a content key for identical execution inputs. Result payloads are hashed and verified on read. Cache counters describe runtime and are excluded from the completed-result hash. Exports include the plan, rejected candidates, planned and executed scopes, aggregate metrics and per-evaluation ledger/equity digests. The optimizer stores compact summaries. The original research backtest remains the source for full quote-by-quote exports.

A single writer can advance the private database at a time. The archive caps at 64 experiments and an approximately 64 MiB SQLite main file at default page size, excluding transient journal overhead. Each optimization snapshot is capped at 150,000 verified source quotes and the selected tape at 50,000. Each API batch is subject to the private request deadline, body limit, rate limits and blocking-worker budget. Local CLI batches are task-bounded and run until interrupted or complete. The database resides at `optimization.sqlite3` in the private market-data directory. Retain the database and its holdout journal together. [Validation protocol](VALIDATION_PROTOCOL.md)
