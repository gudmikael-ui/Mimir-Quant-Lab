# Walk-forward validation protocol

## Chronology and state

Use an immutable verified XAUUSD bid/ask snapshot and predeclare the range, budget, initial balance, data gaps, strategies, objectives, split lengths, costs and final holdout before evaluation. The selected range starts and ends at observed UTC quotes. All intermediate boundaries are half-open UTC elapsed-time intervals. The final holdout starts its declared duration before the observed end and includes the end quote.

For each fold the ordered intervals are train, purge, validation, purge, test and embargo. The next fold's **validation period** starts after the previous test plus the declared embargo, with its own preceding purge. A rolling train holds a fixed duration. An anchored train expands from the experiment start. Later training may legitimately use timestamps observed in earlier fold tests because those tests have finished in chronological time. Test windows do not overlap each other. A final embargo separates the last test from the reserved holdout. Any extra time before the holdout remains unscored. Purge and embargo separate scored decisions. Earlier observations in those intervals can feed the later interval's causal warm-up as market features.

For every scored segment the canonical ledger starts flat with the stated starting cash, zero positions and zero orders. Warm-up runs only indicators on prior observations within the selected tape. It does not size, trade, finance positions or add P&L. Positions open at the final quote are marked, not forcibly closed. Pending orders and undelivered actions are reported and discarded at each segment boundary. Metrics describe independent segment ledgers. Adding their returns is not a validated continuous portfolio simulation.

A verified tape is loaded without applying the quote-gap guard across unrelated segments. Each evaluated scored interval then applies the pinned profile's own guard. Gaps in the untouched holdout cannot influence development ranking. Starting an experiment checks that every segment can structurally support at least three observed quotes and that its worst-case budget fits. Sample adequacy is evaluated from actual closed positions after canonical matching.

## Reset audit

Phase 3A resets all indicators and crosses at a missing UTC minute. This includes ordinary weekend and daily venue breaks. The closure fixture verifies that a five-minute indicator warmed on Friday is unavailable at Monday reopening and appears again only after the required complete Monday candles. There is no invented price, and no venue-specific calendar is inferred. A profile that allows large time gaps still resets indicators, leaving higher-frame strategies with sparse signals where uninterrupted warm-up is impossible. The fictional named profiles use a short gap limit. Custom profiles through the API or CLI can explicitly widen it for analysis, with the associated gap-fill and warm-up assumptions preserved.

Trades use only information known at decision time. The opening or closing order can first execute at the next eligible quote. A delay stress pushes the instruction farther forward in quote time. Regime classification uses only completed observations before or at entry. Price mutation in the holdout and gaps introduced only there leave earlier evaluation histories and selection unchanged, while modifying or rejecting the holdout result when revealed.

## Development and final holdout gates

1. Reject too few closed trades, nonpositive or undefined expectancy, insufficient or undefined profit factor, excessive marked drawdown, liquidation, and execution errors. Apply validation cost degradation and ranking objective availability before choosing fold winners.
2. Freeze the final candidate and fold winners from training and validation. Evaluate fold tests without reranking. Require configured passing-fold consistency for the selection procedure. The fixed finalist also has to pass the last chronological test, which is the only eligible fold test after all its selection inputs. Gate fragile fold-winner test cost scenarios and measured isolated validation optima. Session, delay, regime, parameter and balance results remain diagnostics.
3. Reveal the final holdout explicitly only if development passes. The immutable reveal applies the same lower sample and baseline score gates. A failed or insufficient holdout stays a recorded result. Repeating the same reveal returns its existing record.
4. Starting competing plans reserves development and holdout ranges in the local archive. A plan's development cannot cross an existing reserved holdout and its proposed holdout cannot reuse an existing development range for the same dataset identity. Overlapping holdout claims can coexist until one reveals, then a different plan cannot reveal the same interval, even on an incremental snapshot of the same dataset identity.

The holdout journal is a workflow control within one archive and dataset identity. Operators with raw quote access, another archive, or an aliased feed can inspect the data outside it. Preserve an untouched export and use an independent custodian when stronger isolation matters. Changing the strategy after viewing a holdout requires a genuinely fresh future interval.

## Interpreting results

Candidate attempts, sampled neighbors, fold winners, skipped configurations, errors, failed gates and published test results are retained in the experiment history. Disjoint outgoing test periods reduce temporal leakage, but reused training observations, correlated folds and parameter search still increase selection bias. Scores are neither p-values nor corrected multiple-testing evidence. A different analyst or competing experiment can overfit even if its own workflow obeys the holdout rules. Record every attempt and keep the protocol fixed before inspecting the sealed interval.

Use sufficiently long and rights-cleared genuine data before making market inferences. The synthetic golden fixtures test timing, arithmetic and failure modes. No Trading212 product, costs or fills were verified. Physical iPhone Safari and the software repository license remain open. [Data sources](DATA_SOURCES.md) · [Phase 3B report](PHASE_3B_REPORT.md)
