"""Causal multi-timeframe indicator and condition evaluation."""

from datetime import time
from decimal import Decimal

from core.execution.tape import Quote
from core.research.indicators import Candle, CandleStream, IndicatorState, LONDON, NEW_YORK, local_time
from core.research.schema import Condition, FRAMES, Reference, Strategy


def session_open(session: str, ts: int) -> bool:
    if session == "all":
        return True
    if session == "overlap":
        return session_open("london", ts) and session_open("new_york", ts)
    zone = NEW_YORK if session == "new_york" else LONDON
    stamp = local_time(ts, zone)
    opens = time(9, 30) if session == "new_york" else time(8, 30) if session == "london_after_open" else time(8)
    return stamp.weekday() < 5 and opens <= stamp.time() < time(16)


def matches(condition: Condition, now: dict, before: dict) -> bool:
    def resolve(operand, snapshot):
        if isinstance(operand, Reference):
            return snapshot.get((operand.indicator, operand.component))
        return snapshot.get(operand) if isinstance(operand, str) else operand

    left, right = resolve(condition.left, now), resolve(condition.right, now)
    if left is None or right is None:
        return False
    if condition.op == "gt":
        return left > right
    if condition.op == "gte":
        return left >= right
    if condition.op == "lt":
        return left < right
    if condition.op == "lte":
        return left <= right
    old_left, old_right = resolve(condition.left, before), resolve(condition.right, before)
    if old_left is None or old_right is None:
        return False
    if condition.op == "cross_up":
        return old_left <= old_right and left > right
    return old_left >= old_right and left < right


class Signals:
    def __init__(self, strategy: Strategy):
        self.strategy = strategy
        self.frames = sorted({strategy.decision_timeframe, *(i.timeframe for i in strategy.indicators)},
                             key=FRAMES.__getitem__)
        self.last_minute: int | None = None
        self.missing_minutes = self.gap_events = 0
        self.reset()

    def reset(self):
        self.streams = {frame: CandleStream(frame) for frame in self.frames}
        self.states = {spec.id: IndicatorState(spec) for spec in self.strategy.indicators}
        self.values: dict = {}
        self.previous: dict = {}
        self.previous_close: Decimal | None = None

    def push(self, quote: Quote, elapsed: int) -> tuple[int, dict, dict] | None:
        minute = quote.ts // 60_000_000
        if self.last_minute is not None and minute > self.last_minute + 1:
            self.missing_minutes += minute - self.last_minute - 1
            self.gap_events += 1
            self.reset()
        self.last_minute = minute
        completed: dict[str, Candle] = {}
        for frame, stream in self.streams.items():
            if candle := stream.push(quote):
                completed[frame] = candle
        for spec in self.strategy.indicators:
            if candle := completed.get(spec.timeframe):
                values = self.states[spec.id].push(candle)
                for component in ("value", "signal", "histogram", "upper", "lower"):
                    self.values.pop((spec.id, component), None)
                self.values.update({(spec.id, component): value for component, value in values.items()})
        decision = completed.get(self.strategy.decision_timeframe)
        if decision is None:
            return None
        now = {**self.values, "close": decision.close, "previous_close": self.previous_close,
               "elapsed_bars": Decimal(elapsed)}
        before, self.previous = self.previous, now
        self.previous_close = decision.close
        return decision.start + FRAMES[self.strategy.decision_timeframe] * 1_000_000, now, before
