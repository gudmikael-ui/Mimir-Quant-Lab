"""Accounting-derived metrics. Undefined quantities are serialized as null."""

from datetime import date, timedelta
from decimal import Decimal

from core.execution.engine import DAY_US, ZERO


def daily_statistics(marks, max_gap):
    # Use the last observed equity strictly before each complete UTC boundary.
    epoch = date(1970, 1, 1)
    index = 0
    boundaries = {}
    first_day, last_day = marks[0]["ts_us"] // DAY_US, marks[-1]["ts_us"] // DAY_US
    for day in range(first_day + 1, last_day + 1):
        boundary = day * DAY_US
        while index + 1 < len(marks) and marks[index + 1]["ts_us"] < boundary:
            index += 1
        point = marks[index]
        if 0 < boundary - point["ts_us"] <= min(max_gap, DAY_US):
            boundaries[day] = point["equity"]
    returns = []
    for day in range(first_day + 2, last_day + 1):
        start, end = boundaries.get(day - 1), boundaries.get(day)
        if start is not None and end is not None and start > 0 and end > 0:
            returns.append({"utc_day": (epoch + timedelta(days=day - 1)).isoformat(), "return": end / start - 1})
    expected = max(last_day - first_day - 1, 0)
    if len(returns) < 2 or len(returns) != expected:
        return returns, None, None
    values = [row["return"] for row in returns]
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    downside = sum(min(value, ZERO) ** 2 for value in values) / len(values)
    annual = Decimal(365).sqrt()
    return returns, (mean * annual / variance.sqrt() if variance else None), (
        mean * annual / downside.sqrt() if downside else None
    )


def position_results(ledger, risk_by_position):
    trades = {}
    for row in ledger.ledger:
        kind = row["kind"]
        if kind not in {"entry", "exit", "financing"}:
            continue
        key = row["position_id"]
        if kind == "entry" and key not in trades:
            trades[key] = {
                "position_id": key, "side": row["side"], "opened_at_us": row["ts_us"], "closed_at_us": None,
                "filled_lots": ZERO, "closed_lots": ZERO, "gross_pnl": ZERO,
                "commission": ZERO, "financing": ZERO,
            }
        trade = trades[key]
        if kind == "entry":
            trade["filled_lots"] += row["lots"]
        if kind == "exit":
            trade["closed_lots"] += row["lots"]
            trade["gross_pnl"] += row["gross_pnl"]
            trade["closed_at_us"] = row["ts_us"]
        trade["commission"] += row.get("commission", ZERO)
        trade["financing"] += row.get("financing", ZERO)
    for key, trade in trades.items():
        closed = key not in ledger.positions
        trade["status"] = "closed" if closed else "open"
        trade["net_booked_pnl"] = trade["gross_pnl"] - trade["commission"] - trade["financing"]
        if not closed:
            trade["closed_at_us"] = None
        # Keep intended order risk as the stable denominator, including partial entries.
        trade["planned_risk"] = risk_by_position[key]["planned_risk"]
        trade["r_multiple"] = trade["net_booked_pnl"] / trade["planned_risk"] if closed else None
    return list(trades.values())


def summarize(ledger, marks, risk_by_position, initial):
    trades = position_results(ledger, risk_by_position)
    closed = sorted((trade for trade in trades if trade["status"] == "closed"), key=lambda trade: trade["closed_at_us"])
    outcomes = [trade["net_booked_pnl"] for trade in closed]
    wins, losses = [v for v in outcomes if v > 0], [v for v in outcomes if v < 0]
    win_streak = loss_streak = max_wins = max_losses = 0
    for value in outcomes:
        win_streak = win_streak + 1 if value > 0 else 0
        loss_streak = loss_streak + 1 if value < 0 else 0
        max_wins = max(max_wins, win_streak)
        max_losses = max(max_losses, loss_streak)

    peak = initial
    max_drawdown = max_percent = ZERO
    exposed_us = 0
    for index, mark in enumerate(marks):
        peak = max(peak, mark["equity"])
        drawdown = peak - mark["equity"]
        fraction = drawdown / peak
        mark["drawdown"] = drawdown
        mark["drawdown_fraction"] = fraction
        max_drawdown, max_percent = max(max_drawdown, drawdown), max(max_percent, fraction)
        if index and marks[index - 1]["gross_exposure"] > 0:
            exposed_us += mark["ts_us"] - marks[index - 1]["ts_us"]
    last = marks[-1]
    returns, sharpe, sortino = daily_statistics(marks, ledger.profile.max_quote_gap_seconds * 1_000_000)
    elapsed = last["ts_us"] - marks[0]["ts_us"]
    metrics = {
        "net_pnl": last["equity"] - initial,
        "gross_marked_pnl": ledger.realized + last["equity"] - last["balance"],
        "gross_realized_pnl": ledger.realized,
        "net_booked_pnl": last["balance"] - initial,
        "commissions": ledger.commissions, "financing": ledger.financing,
        "total_booked_costs": ledger.commissions + ledger.financing,
        "max_drawdown": max_drawdown, "max_drawdown_fraction": max_percent,
        "closed_trades": len(closed), "wins": len(wins), "losses": len(losses),
        "break_even_trades": len(closed) - len(wins) - len(losses),
        "win_rate": Decimal(len(wins)) / len(closed) if closed else None,
        "profit_factor": sum(wins, ZERO) / -sum(losses) if losses else None,
        "expectancy": sum(outcomes, ZERO) / len(closed) if closed else None,
        "mean_r": sum(trade["r_multiple"] for trade in closed) / len(closed) if closed else None,
        "max_consecutive_wins": max_wins, "max_consecutive_losses": max_losses,
        "time_exposure_fraction": Decimal(exposed_us) / elapsed if elapsed else None,
        "peak_gross_exposure": max(mark["gross_exposure"] for mark in marks),
        "sharpe": sharpe, "sortino": sortino, "daily_return_samples": len(returns),
    }
    return metrics, trades, returns
