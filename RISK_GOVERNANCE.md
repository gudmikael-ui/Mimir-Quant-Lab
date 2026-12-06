# Risk governance and registry

Version `mimir-governance/1`. The execution and risk thresholds below are mandatory and independent of the chosen scoring weights. Unavailable evidence fails its gate.

| Gate | Default |
| --- | --- |
| Observed full UTC days | At least 20 |
| Closed trades | At least 30 |
| Monte Carlo horizon | At least 30 opportunities |
| Maximum marked drawdown | At most 20% |
| Depletion and liquidation probability | Each 95% or higher Wilson upper bound at most 2% |
| Execution feasibility | At least 90% |
| Out-of-sample consistency | At least 60% positive test folds |
| Trading cost degradation | At most 35% in the worst fold/cost case |
| Missing minutes | At most zero across scored fold windows |
| Provenance | Exact snapshot qualification and genuine-data eligibility |
| Development coverage | Exact strategy won every planned test fold, all baselines replayed and development robustness gates passed |
| Equity validity | Usable positive full-day series, no deterministic liquidation or depletion |

Thresholds are configurable for research evaluation. Explicit promotion requires the same evidence to pass every default numerical gate as well as the selected policy. No weight override can admit a failed strategy. Source qualification must be an explicit, immutable operator attestation tied to recorded import file hashes. It requires a rights reference and a data-quality reference for the exact snapshot. Synthetic imports can never qualify. A provenance reference records the operator's review and does not independently verify vendor claims or legal permission.

Risk probabilities must come from a completed Phase 4A distribution-uncertainty simulation of the same development artifact with at least 30 closed trades and confidence of at least 95%. The canonical source replay itself must use the selected balance and profile. Its selected unstressed scenario must match the normalized profile, account currency, starting balance, exact strategy sizing, compounding behavior and zero depletion floor. Permutations cannot supply the mandatory distribution-risk estimates. The Wilson upper bounds describe conditional simulation uncertainty only. A same-experiment study with different capital or sizing remains diagnostic until matching evidence is produced. Trading-cost degradation uses the replayed target profile and balance. It compares canonical marked net P&L against every configured cost stress per eligible fold. Nonpositive baseline P&L or a failed stress leaves robustness unavailable.

## Strategy lifecycle

The registry stores versioned declarative strategy definitions, ancestry links to existing records, and append-only lifecycle decisions. Definitions have content IDs. Decisions include an expected previous event ID, reason and optional matching evaluation, and form a verifiable hash chain. Editing creates a new definition and can reference earlier IDs. No operation overwrites an existing strategy, decision, qualification or evaluation.

- Discovered can become candidate or archived.
- Candidate can move under research, be rejected or archived.
- Under research can be rejected, suspended, archived or explicitly validated for paper testing with matching non-synthetic evidence.
- Validated can enter the paper-testing lifecycle state with matching approved evidence, or be suspended or archived. The state change does not start a trading runtime.
- Paper testing can be suspended or archived.
- Rejected or suspended can return under research or be archived. Archived is terminal.

Qualification, state changes and evidence review remain operator decisions. Synthetic evidence can document rejection or research status only. No autonomous promotion, recommendation, execution, venue qualification or brokerage integration is implied.

## Machine-readable interfaces

Use `vibe-trade governance submit register|transition|qualify|evaluate path.json`, `vibe-trade governance strategies` and `vibe-trade governance show EVALUATION_ID`. The API schema is available through the authenticated FastAPI OpenAPI endpoint. Private routes are `GET /governance/profiles`, `GET /governance/strategies`, `POST /governance/register`, `POST /governance/transition`, `POST /governance/qualify`, `POST /governance/evaluate`, `GET /governance/evaluations`, and `GET /governance/evaluations/{evaluation_id}`.

A minimal evaluation body has `balance`, `profile` and a `candidates` array of `strategy_id`, `experiment_id` and optional `simulation_id` with `scenario`. Add `scoring`, `gates`, `allocations` or `policy` for custom cases. The output identifies the exact strategy, experiment, development hash, risk result, normalized inputs, source qualification and implementation. Results are content-addressed JSON documents. The bounded archive uses local SQLite, one writer, capped records, 400,000 individual research quote visits and 500,000 joint work quote visits. The private token, request body, deadline and computation limits apply. Lifecycle writes use expected-event checks to reject lost updates.

[Strategy scoring](STRATEGY_SCORING_MODEL.md) · [Portfolio model](PORTFOLIO_MODEL.md)
