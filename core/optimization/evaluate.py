"""Evaluate bounded experiment tasks with the canonical research event loop."""

from bisect import bisect_right
from collections import deque
from dataclasses import replace
from decimal import Context, Decimal, localcontext

from pydantic import ValidationError

from core.execution.engine import wire
from core.execution.models import BrokerProfile, PROFILES
from core.execution.tape import ExecutionError, check_budget
from core.optimization.design import quote_slices
from core.optimization.schema import Stress
from core.research.analytics import summarize
from core.research.indicators import CandleStream
from core.research.runner import digest, evaluate_tape
from core.research.schema import Strategy


def classify_regimes(quotes):
    """Use only completed one-minute candles, with a fixed predeclared classification."""
    stream, window = CandleStream("1m"), deque(maxlen=20)
    last_minute = None
    changes = []
    for index, quote in enumerate(quotes):
        if index % 128 == 0:
            check_budget()
        minute = quote.ts // 60_000_000
        if last_minute is not None and minute > last_minute + 1:
            stream, window = CandleStream("1m"), deque(maxlen=20)
            changes.append((quote.key, "warmup"))
        last_minute = minute
        if candle := stream.push(quote):
            window.append(candle)
            if len(window) == window.maxlen:
                typical_range = sum(item.high - item.low for item in window) / len(window)
                relative_range = typical_range / window[-1].close
                volatility = "high-vol" if relative_range >= Decimal("0.001") else "low-vol"
                move = (window[-1].close - window[0].close) / window[0].close
                trend = "up" if move >= Decimal("0.002") else "down" if move <= Decimal("-0.002") else "flat"
                changes.append((quote.key, f"{volatility}/{trend}"))
    return changes


def segment_trades(trades, ledger, regimes):
    first_entry = {}
    for event in ledger:
        if event["kind"] == "entry":
            first_entry.setdefault(event["position_id"], (event["ts_us"], event["sequence"]))
    keys = [key for key, _ in regimes]
    groups = {}
    for trade in trades:
        if trade["status"] != "closed":
            continue
        index = bisect_right(keys, first_entry[trade["position_id"]]) - 1
        label = regimes[index][1] if index >= 0 else "warmup"
        row = groups.setdefault(label, {"closed_trades": 0, "net_booked_pnl": Decimal(0)})
        row["closed_trades"] += 1
        row["net_booked_pnl"] += trade["net_booked_pnl"]
    return groups


def evaluate(spec, quotes, times, task):
    with localcontext(Context(prec=80)):
        try:
            return _evaluate(spec, quotes, times, task)
        except (ExecutionError, ValidationError) as exc:
            if "budget exceeded" in str(exc).lower():
                raise
            return {"error": str(exc)[:400]}


def _evaluate(spec, quotes, times, task):
    profile = spec.research.profile
    if "profile_override" in task:
        profile = PROFILES[task["profile_override"]].model_copy(
            update={"max_quote_gap_seconds": profile.max_quote_gap_seconds})
    stress = Stress.model_validate(task["stress"]) if "stress" in task else None
    warm, left, right = quote_slices(times, task["bounds"], spec.windows.warmup_minutes)
    if any(times[index] - times[index - 1] > profile.max_quote_gap_seconds * 1_000_000
           for index in range(left + 1, right)):
        raise ExecutionError("Scored interval exceeds the profile quote-gap limit.")
    observed = quotes[warm:right]
    if stress:
        profile = BrokerProfile.model_validate({
            **wire(profile.model_dump()),
            "commission_per_fill": wire(profile.commission_per_fill * stress.commission),
            "commission_bps": wire(profile.commission_bps * stress.commission),
            "slippage_usd": wire(profile.slippage_usd * stress.slippage + (stress.extra_slippage_usd or 0)),
        })
        if stress.spread != 1:
            def widen(quote):
                delta = (quote.ask - quote.bid) * (stress.spread - 1) / 2
                if quote.bid <= delta:
                    raise ExecutionError("Spread stress makes a quote nonpositive.")
                return replace(quote, bid=quote.bid - delta, ask=quote.ask + delta)
            observed = [widen(quote) for quote in observed]
    offset = left - warm
    strategy = Strategy.model_validate(task["strategy"])
    if "session" in task:
        strategy = strategy.model_copy(update={"session": task["session"]})
    balance = Decimal(task.get("balance", spec.research.initial_balance))
    request = spec.research.model_copy(update={"strategy": strategy, "initial_balance": balance, "profile": profile})
    ledger, research, marks = evaluate_tape(request, profile, observed[offset:],
                                            warmup=observed[:offset], delay=stress.delay if stress else 0)
    metrics, trades, _ = summarize(ledger, marks, research.risk_by_position, balance)
    result = {"metrics": metrics, "warmup_quotes": offset, "scored_quotes": len(marks),
              "open_positions": len(ledger.positions),
              "pending_orders": sum(order.status == "pending" for order in ledger.orders.values()),
              "undelivered_actions": len(research.delayed),
              "missing_minute_buckets": research.signals.missing_minutes,
              "risk_skips": len(research.skips), "liquidated": ledger.liquidated,
              "ledger_sha256": digest(ledger.ledger), "equity_sha256": digest(marks)}
    if task.get("regimes"):
        result["regimes"] = segment_trades(trades, ledger.ledger, classify_regimes(observed))
    return wire(result)
