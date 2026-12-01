"""Versioned, allowlisted declarative research input."""

from decimal import Decimal
import re
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, model_validator

from core.execution.models import ExecutionRequest, Identifier, Positive, StrictModel

SCHEMA_VERSION = "mimir-strategy/1"
RESEARCH_VERSION = "mimir-research/1"
Frame = Literal["1m", "5m", "15m", "30m", "1H", "4H", "1D"]
FRAMES = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1H": 3600, "4H": 14400, "1D": 86400}
Period = Annotated[int, Field(strict=True, ge=2, le=250)]
Component = Literal["value", "signal", "histogram", "upper", "lower"]


class Indicator(StrictModel):
    id: Identifier
    kind: Literal["sma", "ema", "rsi", "atr", "adx", "macd", "bollinger", "high", "low", "opening_high", "opening_low"]
    timeframe: Frame
    period: Period = 14
    fast: Period = 12
    slow: Period = 26
    signal: Period = 9
    deviations: Annotated[Positive, Field(le=10)] = Decimal("2")

    @model_validator(mode="after")
    def check_parameters(self):
        if self.kind == "macd" and self.fast >= self.slow:
            raise ValueError("MACD fast period must precede its slow period.")
        if self.kind.startswith("opening_") and self.timeframe != "1m":
            raise ValueError("London opening range indicators require 1m candles.")
        return self


class Reference(StrictModel):
    indicator: Identifier
    component: Component = "value"


def literal_decimal(value: object) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"-?[0-9]{1,12}(?:\.[0-9]{1,8})?", value):
        raise ValueError("Use a decimal string for numeric condition literals.")
    return Decimal(value)


Number = Annotated[Decimal, BeforeValidator(literal_decimal)]
Operand = Reference | Number | Literal["close", "previous_close", "elapsed_bars"]


class Condition(StrictModel):
    left: Operand
    op: Literal["gt", "gte", "lt", "lte", "cross_up", "cross_down"]
    right: Operand


class Risk(StrictModel):
    sizing: Literal["fractional", "fixed"]
    amount: Positive
    stop: Literal["atr", "structure", "fixed"]
    stop_indicator: Identifier | None = None
    stop_distance: Positive
    reward_to_risk: Annotated[Positive, Field(le=100)]
    daily_loss_fraction: Annotated[Positive, Field(le=1)]
    max_exposure_fraction: Annotated[Positive, Field(le=100)]

    @model_validator(mode="after")
    def check_sizing(self):
        if self.sizing == "fractional" and self.amount > 1:
            raise ValueError("Fractional position risk cannot exceed equity.")
        if (self.stop == "fixed") != (self.stop_indicator is None):
            raise ValueError("ATR and structure stops require a stop indicator. Fixed stops omit it.")
        return self


class Strategy(StrictModel):
    version: Literal["mimir-strategy/1"] = SCHEMA_VERSION
    name: Identifier
    decision_timeframe: Frame
    session: Literal["all", "london", "new_york", "london_after_open", "overlap"] = "all"
    side: Literal["buy", "sell"] = "buy"
    indicators: Annotated[list[Indicator], Field(max_length=20)]
    entry: Annotated[list[Condition], Field(min_length=1, max_length=12)]
    exit: Annotated[list[Condition], Field(max_length=12)] = Field(default_factory=list)
    risk: Risk

    @model_validator(mode="after")
    def check_references(self):
        by_id = {item.id: item.kind for item in self.indicators}
        if len(by_id) != len(self.indicators):
            raise ValueError("Indicator IDs must be unique.")
        for rule in (*self.entry, *self.exit):
            for operand in (rule.left, rule.right):
                if isinstance(operand, Reference):
                    kind = by_id.get(operand.indicator)
                    extra = {"macd": {"signal", "histogram"}, "bollinger": {"upper", "lower"}}
                    if not kind or (operand.component != "value" and operand.component not in extra.get(kind, set())):
                        raise ValueError("Condition refers to an unavailable indicator component.")
        if self.risk.stop != "fixed":
            expected = "atr" if self.risk.stop == "atr" else ("low" if self.side == "buy" else "high")
            if by_id.get(self.risk.stop_indicator) != expected:
                raise ValueError(f"The selected stop requires a {expected} indicator.")
        return self


class ResearchRequest(ExecutionRequest):
    version: Literal["mimir-research/1"] = RESEARCH_VERSION
    strategy: Strategy
    actions: Annotated[list, Field(max_length=0)] = Field(default_factory=list, exclude=True)
