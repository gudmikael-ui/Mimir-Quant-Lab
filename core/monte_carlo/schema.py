"""Bounded input for ledger-based simulation."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from core.execution.models import BrokerProfile, Exact, Identifier, Positive, StrictModel

VERSION = "mimir-monte-carlo/1"
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Amount = Annotated[Positive, Field(le=1_000_000)]
Factor = Annotated[Positive, Field(ge=1, le=10)]


class Sample(StrictModel):
    """Explicit synthetic outcome, measured per underlying unit in USD."""

    segment: Identifier
    regime: Identifier = "unknown"
    entry_usd: Amount
    gross_usd: Annotated[str, Field(pattern=r"^-?[0-9]{1,12}(\.[0-9]{1,8})?$")]
    risk_usd: Amount
    adverse_usd: Exact
    spread_usd: Exact = Decimal(0)
    financing_usd: Exact = Decimal(0)
    delay_delta_usd: Annotated[list[Annotated[str, Field(pattern=r"^-?[0-9]{1,12}(\.[0-9]{1,8})?$")] | None],
                               Field(max_length=5)] = Field(default_factory=list)


class Synthetic(StrictModel):
    label: Literal["synthetic"]
    samples: Annotated[list[Sample], Field(min_length=2, max_length=500)]


class Stress(StrictModel):
    spread: Factor = Decimal(1)
    commission: Factor = Decimal(1)
    financing: Annotated[Exact, Field(le=10)] = Decimal(1)
    extra_slippage_usd: Annotated[Exact, Field(le=1000)] = Decimal(0)
    delay_events: Annotated[int, Field(strict=True, ge=0, le=5)] = 0
    expectancy_drag_r: Annotated[Exact, Field(le=10)] = Decimal(0)
    loss_cluster: Annotated[Exact, Field(le=1)] = Decimal(0)
    loss_gap_usd: Annotated[Exact, Field(le=1000)] = Decimal(0)


class Scenario(StrictModel):
    name: Identifier
    balance: Amount
    sizing: Literal["fractional", "fixed"] = "fractional"
    risk: Annotated[Exact, Field(le=100_000)] = Decimal("0.01")
    compounding: bool = True
    profile: BrokerProfile | Literal["fictional-micro-usd", "fictional-standard-usd"] = "fictional-micro-usd"
    depletion_floor: Annotated[Exact, Field(le=1_000_000)] = Decimal(0)
    target: Amount | None = None
    stress: Stress = Field(default_factory=Stress)

    @model_validator(mode="after")
    def check_risk(self):
        if self.sizing == "fractional" and self.risk > 1:
            raise ValueError("Fractional risk cannot exceed 100%.")
        if self.depletion_floor >= self.balance:
            raise ValueError("Depletion floor must be below starting equity.")
        return self


class Simulation(StrictModel):
    version: Literal["mimir-monte-carlo/1"] = VERSION
    experiment_id: Hash | None = None
    synthetic: Synthetic | None = None
    method: Literal["permutation", "bootstrap", "moving_block", "stationary", "regime"] = "bootstrap"
    seed: Annotated[int, Field(strict=True, ge=0, le=4_294_967_295)] = 0
    paths: Annotated[int, Field(strict=True, ge=1000, le=100_000)] = 1000
    horizon: Annotated[int, Field(strict=True, ge=1, le=500)]
    block_length: Annotated[int, Field(strict=True, ge=2, le=100)] = 5
    min_trades: Annotated[int, Field(strict=True, ge=2, le=500)] = 30
    drawdowns: Annotated[list[Annotated[Positive, Field(le=1)]], Field(min_length=1, max_length=8)] = [
        Decimal("0.10"), Decimal("0.25"), Decimal("0.50"),
    ]
    confidence: Literal["0.90", "0.95", "0.99"] = "0.95"
    max_steps: Annotated[int, Field(strict=True, ge=1000, le=30_000_000)] = 3_000_000
    scenarios: Annotated[list[Scenario], Field(min_length=1, max_length=12)]

    @model_validator(mode="after")
    def check_source_and_budget(self):
        if (self.experiment_id is None) == (self.synthetic is None):
            raise ValueError("Choose one source: walk-forward fold tests or explicitly synthetic outcomes.")
        if len({scenario.name for scenario in self.scenarios}) != len(self.scenarios):
            raise ValueError("Scenario names must be unique.")
        if len(set(self.drawdowns)) != len(self.drawdowns):
            raise ValueError("Drawdown thresholds must be unique.")
        if self.paths * self.horizon * len(self.scenarios) > self.max_steps:
            raise ValueError("Path × horizon × scenario count exceeds max_steps.")
        if self.method in ("permutation", "regime") and any(s.stress.loss_cluster for s in self.scenarios):
            raise ValueError("Explicit loss clustering requires an unrestricted bootstrap method.")
        return self
