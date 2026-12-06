# Strategy scoring model

Version `mimir-governance/1`. A score compares research evidence, conditional on the specified XAUUSD snapshot, broker profile, balance and policy. Eligibility is determined separately. Synthetic and incomplete evidence can carry diagnostic scores.

| Scoring dimension | Balanced | Conservative | Aggressive |
| --- | ---: | ---: | ---: |
| Capital protection | 35% | 50% | 25% |
| Net returns | 25% | 10% | 45% |
| Consistency | 20% | 20% | 10% |
| Market adaptability | 10% | 10% | 10% |
| Execution feasibility | 10% | 10% | 10% |

The API accepts custom integer percentage weights with all five dimension keys and a sum of 100. Each normalized component lies between zero and one, and contribution is normalized value × percentage weight. Missing components render as unavailable and contribute zero. They are never silently reweighted.

| Dimension | Normalization |
| --- | --- |
| Capital protection | Mean of one minus observed max fold drawdown, one minus the Monte Carlo depletion Wilson upper bound and one minus the liquidation upper bound. Clamp each to [0, 1]. Require all three inputs. |
| Net returns | Clamp `0.5 × (1 + geometric_daily / daily_return_target)` to [0, 1]. Default target is 0.002 per full UTC day. Consequently, zero return earns half the return points and a negative return at the target magnitude earns zero. |
| Consistency | Number of profitable canonical development test folds divided by planned fold count. Unreplayed folds do not count as profitable. |
| Market adaptability | Count of six causal trend/volatility buckets with at least two closed trades and positive net booked P&L, divided by six. If there is no bucket with at least two trades, the component is unavailable. |
| Execution feasibility | Lower of the observed filled-entry proportion and one minus the Monte Carlo upper bound for any infeasible order along a path. Both inputs are required. Report the observed value separately. |

Eligible results rank first, then weighted score descending, then immutable strategy ID ascending. Ineligible scores are diagnostic and excluded from the Pareto front. Pareto dominance uses all five normalized components unweighted, with unavailable components contributing zero.

## Return construction

Only baseline fold-winner test entries matching the exact registered strategy definition are replayed. The original canonical fold ledger must match the Phase 3B hash. Each independent fold is replayed with the requested starting balance and broker profile, with only earlier quotes for indicator warm-up. The final holdout document is outside the evidence query. Later price changes cannot change earlier decisions.

Daily return compares canonical marked equity across full scored UTC days. Earlier partial-day marks can establish the opening equity of the first full day, but partial days are excluded from the return series. A quote-free day can carry forward cash at zero return only if the last observed state is flat. An exposed day requires an end-of-day mark within the broker quote-gap threshold. An invalid or nonpositive day blocks geometric ranking. No days between separate fold boundaries are filled in. Spread and slippage are in the fills. Fees and financing are in canonical equity.

Weekly, monthly and annual observations chain the included daily growth factors. Each bucket reports observed days. A partially observed year is an observed period return with no projection to a full year. The daily geometric mean chains nonoverlapping scored days and takes the root by observed day count. Because capital resets between folds, this is a composite score input rather than a portfolio account statement. Reports include observed-day dispersion, best and worst days, negative periods, and invalid days. Dispersion is descriptive uncertainty. Serial dependence, optimizer selection and limited regimes preclude interpreting it as a confidence interval for future performance.

Trend and volatility labels use the existing Phase 3B classifier. It reads 20 prior completed one-minute candles, with one quote-sequence-aware label at entry. Up, down and flat are distinguished by ±0.2% close movement. High-volatility labels use the canonical classifier's 0.1% average relative intraminute range threshold. Missing-minute resets warm-up. Regime outcomes show closed net P&L after costs and omit open positions from regime-specific performance. [Validation protocol](VALIDATION_PROTOCOL.md)

[Risk governance](RISK_GOVERNANCE.md) · [Portfolio model](PORTFOLIO_MODEL.md)
