# Research broker profile schema

A run accepts one of the named fictional profiles or a complete profile object. Fields are validated by [BrokerProfile](core/execution/models.py). Finance, price and quantity parameters are decimal strings with up to 12 integer and eight fractional digits. Send values like `"0.01"`. Integer counters use JSON integers. Unknown fields are rejected.

| Field | Meaning and constraints | Default |
|---|---|---|
| `name` | Research label, 1–80 characters | Required |
| `account_currency` | Three uppercase letters used as the account reporting label | USD |
| `account_per_usd` | Positive static number of account currency units per USD. USD requires 1. Other currencies must explicitly supply a scenario rate. | 1 for USD |
| `currency_decimals` | Account settlement decimal places, 0–8 | 2 |
| `contract_size` | Positive underlying units per lot, such as ounces per lot for XAUUSD | Required |
| `min_lots` | Positive minimum opening order quantity. It must be a multiple of `lot_step`. Partial fills and reductions may leave smaller positions. | Required |
| `lot_step` | Positive quantity grid for submitted quantities and modeled fills | Required |
| `leverage` | Decimal between 1 and 100 | 1 |
| `initial_margin_rate` | Fraction between 0 and 1. Effective rate is max(configured rate, 1/leverage). | 0 |
| `maintenance_margin_rate` | Fraction between 0 and effective initial margin rate | 0 |
| `slippage_usd` | Nonnegative absolute USD slippage per underlying unit, applied in the adverse direction | 0 |
| `commission_bps` | Nonnegative basis points of account-currency notional per fill, up to 10,000 | 0 |
| `commission_per_fill` | Nonnegative fixed charge in account currency per fill | 0 |
| `long_financing_bps`, `short_financing_bps` | Nonnegative basis points per UTC midnight by side, up to 10,000 | 0 |
| `max_fill_lots_per_quote` | Optional positive simulated capacity, multiple of lot step. Shared across regular fills. | null |
| `max_quote_gap_seconds` | Maximum elapsed seconds between adjacent selected quotes, integer 1–604,800 | 300 |

`fictional-micro-usd` uses one underlying unit per lot, 0.01 minimum and step, 10× leverage, 5% maintenance, USD 0.02 slippage, 2 bps commissions and 1 bp of daily financing per side. `fictional-standard-usd` uses 100 units per lot, 0.01 minimum and step, 20× leverage, 2.5% maintenance and 1 bp commission. Their spreads come from the fixture quotes. These are intentionally fictional research cases. At synthetic XAUUSD near USD 2,300, the tested micro order could enter from each USD 10, 50, 100 and 1,000 balance. The tested standard minimum could enter at USD 1,000 and was rejected at USD 10, 50 and 100. These tests are affordability examples under the disclosed model.

## Trading212 qualification checklist

There is no Trading212 profile and no inferred correspondence between a Dukascopy quote and a Trading212 fill. Before a broker-specific profile can be approved, obtain dated primary evidence for the exact Trading212 entity, account jurisdiction, account type and gold instrument. Verify product identifiers, units per contract, smallest quantity, volume step, tick size, initial and maintenance margin tiers, liquidation policy, commissions, FX charges, daily financing, rollover/three-day charges and trading hours. Also verify entitlement to venue prices and any execution export. Compare the rules against authorized historical evidence with hand-calculated examples. The current engine uses a constant leverage floor, static FX, no venue hours schema and simplified whole-account liquidation. Document any remaining differences before claiming compatibility. [Trading212 legal documentation](https://www.trading212.com/legal-documentation)

See [EXECUTION_MODEL.md](EXECUTION_MODEL.md) for settlement, timing and risk rules.
