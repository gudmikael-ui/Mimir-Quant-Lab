"""Streaming indicator state on completed, UTC-aligned midpoint candles."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from importlib.resources import files
from zoneinfo import ZoneInfo

from core.execution.tape import Quote
from core.research.schema import FRAMES, Indicator

MICROS = 1_000_000
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
def research_zone(name: str) -> ZoneInfo:
    with files("tzdata.zoneinfo").joinpath(*name.split("/")).open("rb") as source:
        return ZoneInfo.from_file(source, key=name)


LONDON = research_zone("Europe/London")
NEW_YORK = research_zone("America/New_York")


def local_time(ts: int, zone: ZoneInfo) -> datetime:
    return (EPOCH + timedelta(microseconds=ts)).astimezone(zone)


@dataclass
class Candle:
    start: int
    high: Decimal
    low: Decimal
    close: Decimal

    def add(self, price: Decimal):
        self.high = max(self.high, price)
        self.low = min(self.low, price)
        self.close = price


class CandleStream:
    def __init__(self, frame: str):
        self.width = FRAMES[frame] * MICROS
        self.current: Candle | None = None
        self.initial = True

    def push(self, quote: Quote) -> Candle | None:
        bucket = quote.ts // self.width * self.width
        price = (quote.bid + quote.ask) / 2
        prior = self.current
        if prior is None:
            self.current = Candle(bucket, price, price, price)
            self.initial = quote.ts != bucket
            return None
        if prior.start == bucket:
            prior.add(price)
            return None
        self.current = Candle(bucket, price, price, price)
        missing = bucket != prior.start + self.width
        ready = not self.initial
        self.initial = False
        return prior if ready and not missing else None


class Average:
    def __init__(self, period: int, alpha: Decimal):
        self.period = period
        self.alpha = alpha
        self.count = 0
        self.total = Decimal(0)
        self.value: Decimal | None = None

    def push(self, number: Decimal) -> Decimal | None:
        if self.value is None:
            self.count += 1
            self.total += number
            if self.count == self.period:
                self.value = self.total / self.period
        else:
            self.value += self.alpha * (number - self.value)
        return self.value


class IndicatorState:
    def __init__(self, spec: Indicator):
        self.spec = spec
        n = spec.period
        self.window = deque(maxlen=n)
        self.previous: Candle | None = None
        self.average = Average(n, Decimal(2) / (n + 1))
        self.wilder = Average(n, Decimal(1) / n)
        self.positive = Average(n, Decimal(1) / n)
        self.negative = Average(n, Decimal(1) / n)
        self.dx = Average(n, Decimal(1) / n)
        self.fast = Average(spec.fast, Decimal(2) / (spec.fast + 1))
        self.slow = Average(spec.slow, Decimal(2) / (spec.slow + 1))
        self.signal = Average(spec.signal, Decimal(2) / (spec.signal + 1))
        self.opening_date = None
        self.opening = deque(maxlen=30)

    def push(self, candle: Candle) -> dict[str, Decimal]:
        kind = self.spec.kind
        previous, self.previous = self.previous, candle
        if kind in ("sma", "bollinger", "high", "low"):
            return self.rolling(candle)
        if kind == "ema":
            value = self.average.push(candle.close)
        elif kind == "macd":
            fast, slow = self.fast.push(candle.close), self.slow.push(candle.close)
            if fast is None or slow is None:
                return {}
            value = fast - slow
            signal = self.signal.push(value)
            return {"value": value, **({"signal": signal, "histogram": value - signal} if signal is not None else {})}
        elif kind.startswith("opening_"):
            return self.opening_range(candle)
        elif previous is None:
            return {}
        elif kind == "rsi":
            delta = candle.close - previous.close
            gain = self.positive.push(max(delta, Decimal(0)))
            loss = self.negative.push(max(-delta, Decimal(0)))
            value = None if gain is None or loss is None else (
                Decimal(100) * gain / (gain + loss) if gain + loss else Decimal(50)
            )
        else:
            true_range = max(candle.high - candle.low, abs(candle.high - previous.close),
                             abs(candle.low - previous.close))
            value = self.wilder.push(true_range)
            if kind == "adx":
                up, down = candle.high - previous.high, previous.low - candle.low
                plus = self.positive.push(up if up > max(down, 0) else Decimal(0))
                minus = self.negative.push(down if down > max(up, 0) else Decimal(0))
                if plus is None or minus is None:
                    return {}
                value = self.dx.push(100 * abs(plus - minus) / (plus + minus) if plus + minus else Decimal(0))
        return {} if value is None else {"value": value}

    def rolling(self, candle: Candle) -> dict[str, Decimal]:
        # Structure uses the previous N completed candles, excluding the signal candle.
        if self.spec.kind in ("high", "low"):
            ready = len(self.window) == self.spec.period
            if ready:
                value = (max(item.high for item in self.window) if self.spec.kind == "high"
                         else min(item.low for item in self.window))
            self.window.append(candle)
            return {"value": value} if ready else {}
        self.window.append(candle)
        if len(self.window) < self.spec.period:
            return {}
        mean = sum(item.close for item in self.window) / self.spec.period
        if self.spec.kind == "sma":
            return {"value": mean}
        deviation = (sum((item.close - mean) ** 2 for item in self.window) / self.spec.period).sqrt()
        width = self.spec.deviations * deviation
        return {"value": mean, "upper": mean + width, "lower": mean - width}

    def opening_range(self, candle: Candle) -> dict[str, Decimal]:
        stamp = local_time(candle.start, LONDON)
        if stamp.date() != self.opening_date:
            self.opening.clear()
            self.opening_date = stamp.date()
        if time(8) <= stamp.time() < time(8, 30):
            self.opening.append(candle)
        if len(self.opening) != 30:
            return {}
        # The range may be used only after the final 08:29 candle closes.
        value = (max(item.high for item in self.opening) if self.spec.kind == "opening_high"
                 else min(item.low for item in self.opening))
        return {"value": value}
