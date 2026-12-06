"""Illustrative, unvalidated strategy hypotheses."""

from core.research.schema import Strategy


def indicator(name, kind, period=14, timeframe="1m"):
    return {"id": name, "kind": kind, "period": period, "timeframe": timeframe}


def rule(left, op, right):
    def operand(value):
        return {"indicator": value[1:]} if value.startswith("@") else value
    return {"left": operand(left), "op": op, "right": operand(right)}


BASE_RISK = {
    "sizing": "fractional", "amount": "0.01", "stop": "atr",
    "stop_indicator": "atr", "stop_distance": "2", "reward_to_risk": "2",
    "daily_loss_fraction": "0.03", "max_exposure_fraction": "2",
}


def preset(name, indicators, entry, exit=(), *, session="all", side="buy", risk=None):
    return Strategy.model_validate({
        "name": name, "decision_timeframe": "1m", "session": session, "side": side,
        "indicators": indicators, "entry": entry, "exit": list(exit),
        "risk": risk or BASE_RISK,
    })


ATR = indicator("atr", "atr")
BENCHMARK_RISK = {**BASE_RISK, "stop": "fixed", "stop_indicator": None, "stop_distance": "2"}

PRESETS = [
    preset("ema-20-50-100", [ATR, indicator("ema20", "ema", 20), indicator("ema50", "ema", 50),
                            indicator("ema100", "ema", 100)],
           [rule("@ema20", "gt", "@ema50"), rule("@ema50", "gt", "@ema100")],
           [rule("@ema20", "lt", "@ema50")]),
    preset("ema-rsi-pullback", [ATR, indicator("fast", "ema", 20), indicator("trend", "ema", 50, "5m"),
                                indicator("rsi", "rsi")],
           [rule("close", "gt", "@trend"), rule("close", "cross_up", "@fast"), rule("@rsi", "gt", "50")],
           [rule("close", "lt", "@fast")]),
    preset("london-opening-range", [ATR, indicator("range", "opening_high")],
           [rule("close", "gt", "@range")], session="london_after_open"),
    preset("atr-breakout", [ATR, indicator("high", "high", 20)],
           [rule("close", "cross_up", "@high"), rule("@atr", "gt", "0.1")]),
    preset("flat-benchmark", [], [rule("close", "lt", "close")], risk=BENCHMARK_RISK),
    preset("long-5-bar-benchmark", [], [rule("close", "gte", "close")],
           [rule("elapsed_bars", "gte", "5")], risk=BENCHMARK_RISK),
    preset("short-5-bar-benchmark", [], [rule("close", "gte", "close")],
           [rule("elapsed_bars", "gte", "5")], side="sell", risk=BENCHMARK_RISK),
]
