"""Validated research instructions. Monetary and quantity inputs use decimal strings."""

from __future__ import annotations

from decimal import Decimal
import re
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

ENGINE_VERSION = "mimir-quote-execution/1"
MAX_ACTIONS = 200
MAX_QUOTES = 50_000
MAX_SNAPSHOT_QUOTES = 2_000_000
Side = Literal["buy", "sell"]


def exact_decimal(value: object) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,8})?", value):
        raise ValueError("Use a nonnegative decimal string with up to eight fractional digits.")
    return Decimal(value)


Exact = Annotated[Decimal, BeforeValidator(exact_decimal)]
Positive = Annotated[Exact, Field(gt=0)]
Identifier = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[a-zA-Z0-9_-]+$")]
Timestamp = Annotated[str, Field(min_length=20, max_length=40)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class BrokerProfile(StrictModel):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    account_currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] = "USD"
    account_per_usd: Positive = Decimal("1")
    currency_decimals: Annotated[int, Field(strict=True, ge=0, le=8)] = 2
    contract_size: Positive
    min_lots: Positive
    lot_step: Positive
    leverage: Annotated[Positive, Field(ge=1, le=100)] = Decimal("1")
    initial_margin_rate: Annotated[Exact, Field(le=1)] = Decimal("0")
    maintenance_margin_rate: Annotated[Exact, Field(le=1)] = Decimal("0")
    slippage_usd: Exact = Decimal("0")
    commission_bps: Annotated[Exact, Field(le=10_000)] = Decimal("0")
    commission_per_fill: Exact = Decimal("0")
    long_financing_bps: Annotated[Exact, Field(le=10_000)] = Decimal("0")
    short_financing_bps: Annotated[Exact, Field(le=10_000)] = Decimal("0")
    max_fill_lots_per_quote: Positive | None = None
    max_quote_gap_seconds: Annotated[int, Field(strict=True, ge=1, le=7 * 86_400)] = 300

    @model_validator(mode="after")
    def valid_profile(self):
        if self.account_currency == "USD" and self.account_per_usd != 1:
            raise ValueError("USD accounts require account_per_usd of 1.")
        if self.account_currency != "USD" and "account_per_usd" not in self.model_fields_set:
            raise ValueError("A non-USD account requires an explicit account_per_usd scenario rate.")
        if self.min_lots % self.lot_step or (
            self.max_fill_lots_per_quote is not None and self.max_fill_lots_per_quote % self.lot_step
        ):
            raise ValueError("Minimum lots and the quote fill cap must align to lot_step.")
        if (self.maintenance_margin_rate > self.initial_margin_rate
                and self.maintenance_margin_rate * self.leverage > 1):
            raise ValueError("Maintenance margin cannot exceed effective initial margin.")
        return self


PROFILES = {
    "fictional-micro-usd": BrokerProfile.model_validate({
        "name": "Fictional USD micro research", "contract_size": "1",
        "min_lots": "0.01", "lot_step": "0.01", "leverage": "10",
        "maintenance_margin_rate": "0.05", "slippage_usd": "0.02",
        "commission_bps": "2", "long_financing_bps": "1", "short_financing_bps": "1",
    }),
    "fictional-standard-usd": BrokerProfile.model_validate({
        "name": "Fictional USD standard research", "contract_size": "100",
        "min_lots": "0.01", "lot_step": "0.01", "leverage": "20",
        "maintenance_margin_rate": "0.025", "commission_bps": "1",
    }),
}


class EventAction(StrictModel):
    at: Timestamp
    sequence: Annotated[int, Field(strict=True, ge=0, le=999_999_999)] = 0
    order_id: Identifier


class Submission(EventAction):
    action: Literal["submit"]
    side: Side
    order_type: Literal["market", "limit", "stop"]
    lots: Positive
    price: Positive | None = None
    reduce_position: Identifier | None = None
    stop_loss: Positive | None = None
    take_profit: Positive | None = None

    @model_validator(mode="after")
    def valid_submission(self):
        if (self.order_type == "market") != (self.price is None):
            raise ValueError("Limit and stop orders require price. Market orders omit it.")
        if self.reduce_position and (self.stop_loss is not None or self.take_profit is not None):
            raise ValueError("Protective prices belong to opening orders.")
        return self


class Cancellation(EventAction):
    action: Literal["cancel"]


Action = Annotated[Submission | Cancellation, Field(discriminator="action")]


class ExecutionRequest(StrictModel):
    engine_version: Literal["mimir-quote-execution/1"] = ENGINE_VERSION
    dataset_id: Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]
    snapshot_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    start: Timestamp
    end: Timestamp
    profile: BrokerProfile | Literal["fictional-micro-usd", "fictional-standard-usd"]
    initial_balance: Annotated[Positive, Field(le=1_000_000_000)]
    actions: Annotated[list[Action], Field(max_length=MAX_ACTIONS)]
