"""Chronological net returns, evidence thresholds and deterministic scores."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from core.execution.engine import DAY_US, ZERO

ONE = Decimal(1)
EPOCH = date(1970, 1, 1)


def net_returns(segments, max_mark_gap_us=DAY_US):
    """Chain full scored UTC days. Flat observed days have zero return."""
    days = {}
    invalid = 0
    for bounds, marks, balance in segments:
        if not marks:
            continue
        start, end = bounds
        first = (start + DAY_US - 1) // DAY_US
        last = end // DAY_US
        index = 0
        previous = balance
        last_exposed = False
        for day in range(start // DAY_US, last):
            latest = None
            latest_ts = None
            boundary = (day + 1) * DAY_US
            while index < len(marks) and marks[index]["ts_us"] < boundary:
                latest = marks[index]["equity"]
                latest_ts = marks[index]["ts_us"]
                last_exposed = marks[index]["gross_exposure"] > 0
                index += 1
            if day >= first:
                label = (EPOCH + timedelta(days=day)).isoformat()
                if label in days:
                    raise ValueError("Scored calendar days overlap.")
                stale = last_exposed and (latest_ts is None or boundary - latest_ts > max_mark_gap_us)
                if previous <= 0 or stale or (latest is not None and latest <= 0):
                    invalid += 1
                    days[label] = None
                else:
                    days[label] = latest / previous - 1 if latest is not None else ZERO
            if latest is not None:
                previous = latest
    values = [item for item in days.values() if item is not None]
    aggregates = {key: defaultdict(list) for key in ("weekly", "monthly", "annual")}
    for label, value in sorted(days.items()):
        point = date.fromisoformat(label)
        week = point.isocalendar()
        for name, period in (("weekly", f"{week.year}-W{week.week:02}"), ("monthly", label[:7]), ("annual", label[:4])):
            aggregates[name][period].append(value)
    return {
        "daily": dict(sorted(days.items())),
        **{name: {period: {"observed_days": len(items), "net_return": compound(items)}
                  for period, items in sorted(buckets.items())}
           for name, buckets in aggregates.items()},
        "observed_days": len(values), "invalid_days": invalid, "negative_days": sum(item < 0 for item in values),
        "geometric_daily": ((compound(values) + 1) ** (ONE / len(values)) - 1 if values and not invalid else None),
        "daily_dispersion": dispersion(values), "negative_periods": {
            name: sum((value := compound(items)) is not None and value < 0 for items in buckets.values())
            for name, buckets in aggregates.items()},
        "worst_daily": min(values, default=None), "best_daily": max(values, default=None),
    }


def compound(values):
    if any(value is None for value in values):
        return None
    capital = ONE
    for value in values:
        capital *= 1 + value
    return capital - 1


def dispersion(values):
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return (sum((item - mean) ** 2 for item in values) / (len(values) - 1)).sqrt()


def correlation(x, y):
    shared = sorted(key for key in x.keys() & y.keys() if x[key] is not None and y[key] is not None)
    if len(shared) < 3:
        return {"observations": len(shared), "pearson": None}
    a, b = [x[key] for key in shared], [y[key] for key in shared]
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    variance = sum((v - ma) ** 2 for v in a) * sum((v - mb) ** 2 for v in b)
    return {"observations": len(shared), "pearson": (
        max(-ONE, min(ONE, sum((u - ma) * (v - mb) for u, v in zip(a, b)) / variance.sqrt())) if variance else None)}


def band(value):
    return max(ZERO, min(ONE, value))


def gate_results(metrics, policy):
    checks = [
        ("sample_days", metrics["days"], ">=", policy.min_days),
        ("closed_trades", metrics["trades"], ">=", policy.min_trades),
        ("risk_horizon", metrics["risk_horizon"], ">=", policy.min_risk_horizon),
        ("drawdown", metrics["drawdown"], "<=", policy.max_drawdown),
        ("depletion_upper", metrics["depletion"], "<=", policy.max_depletion),
        ("liquidation_upper", metrics["liquidation"], "<=", policy.max_liquidation),
        ("execution_feasibility", metrics["feasibility"], ">=", policy.min_feasibility),
        ("oos_consistency", metrics["consistency"], ">=", policy.min_consistency),
        ("cost_degradation", metrics["cost_degradation"], "<=", policy.max_cost_degradation),
        ("missing_minutes", metrics["missing_minutes"], "<=", policy.max_missing_minutes),
        ("qualified_provenance", metrics["qualified"], "==", True),
        ("complete_oos", metrics["complete"], "==", True),
        ("positive_equity_series", metrics["valid_returns"], "==", True),
        ("no_observed_capital_breach", metrics["no_realized_breach"], "==", True),
    ]
    return [{"gate": name, "observed": value, "comparison": op, "threshold": threshold,
             "passed": value is not None and (value >= threshold if op == ">=" else value <= threshold
                                               if op == "<=" else value == threshold)}
            for name, value, op, threshold in checks]


def scores(metrics, scoring):
    weights = scoring.resolved()
    protection = [metrics[name] for name in ("drawdown", "depletion", "liquidation")]
    daily = metrics["geo"]
    components = {
        "capital_protection": sum(band(1 - item) for item in protection) / 3 if None not in protection else None,
        "net_returns": band((1 + daily / scoring.daily_return_target) / 2) if daily is not None else None,
        "consistency": metrics["consistency"],
        "market_adaptability": metrics["adaptability"],
        "execution_feasibility": metrics["feasibility"],
    }
    rows = {name: {"normalized": value, "weight_percent": weights[name],
                   "contribution": (value or ZERO) * weights[name]} for name, value in components.items()}
    return {"score": sum(item["contribution"] for item in rows.values()), "components": rows}


def order_rows(rows):
    def dominates(a, b):
        aa = [row["normalized"] or ZERO for row in a["scores"]["components"].values()]
        bb = [row["normalized"] or ZERO for row in b["scores"]["components"].values()]
        return all(x >= y for x, y in zip(aa, bb)) and any(x > y for x, y in zip(aa, bb))

    eligible = [row for row in rows if row["eligible"]]
    front = sorted(row["strategy_id"] for row in eligible if not any(dominates(other, row) for other in eligible))
    ordered = sorted(rows, key=lambda row: (not row["eligible"], -row["scores"]["score"], row["strategy_id"]))
    return ordered, front
