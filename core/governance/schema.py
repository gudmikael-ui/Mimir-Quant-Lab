"""Versioned governance input, without programmable rules."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from core.execution.models import BrokerProfile, Exact, Identifier, Positive, StrictModel, Timestamp
from core.research.schema import Strategy

VERSION = "mimir-governance/1"
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Unit = Annotated[Exact, Field(le=1)]
Label = Annotated[str, Field(min_length=1, max_length=250)]
Balance = Annotated[Positive, Field(le=1_000_000)]
Lifecycle = Literal["discovered", "candidate", "under_research", "rejected",
                    "validated_for_paper_testing", "paper_testing", "suspended", "archived"]
DIMENSIONS = ("capital_protection", "net_returns", "consistency", "market_adaptability", "execution_feasibility")
PROFILES = {
    "balanced": (35, 25, 20, 10, 10),
    "conservative": (50, 10, 20, 10, 10),
    "aggressive": (25, 45, 10, 10, 10),
}


class Registration(StrictModel):
    strategy: Strategy
    parents: Annotated[list[Hash], Field(max_length=4)] = Field(default_factory=list)
    note: Label


class Transition(StrictModel):
    strategy_id: Hash
    expected_event: Hash
    state: Lifecycle
    reason: Label
    evidence: Hash | None = None


class Gates(StrictModel):
    min_days: Annotated[int, Field(strict=True, ge=2, le=100)] = 20
    min_trades: Annotated[int, Field(strict=True, ge=2, le=200)] = 30
    min_risk_horizon: Annotated[int, Field(strict=True, ge=10, le=500)] = 30
    max_drawdown: Unit = Decimal("0.2")
    max_depletion: Unit = Decimal("0.02")
    max_liquidation: Unit = Decimal("0.02")
    min_feasibility: Unit = Decimal("0.9")
    min_consistency: Unit = Decimal("0.6")
    max_cost_degradation: Unit = Decimal("0.35")
    max_missing_minutes: Annotated[int, Field(strict=True, ge=0, le=10_000)] = 0


class Scoring(StrictModel):
    profile: Literal["balanced", "conservative", "aggressive", "custom"] = "balanced"
    weights: dict[str, Annotated[int, Field(strict=True, ge=0, le=100)]] | None = None
    daily_return_target: Annotated[Positive, Field(le=1)] = Decimal("0.002")

    @model_validator(mode="after")
    def validate_weights(self):
        if self.profile == "custom":
            if self.weights is None or set(self.weights) != set(DIMENSIONS) or sum(self.weights.values()) != 100:
                raise ValueError("Custom weights must specify all five dimensions and total 100.")
        elif self.weights is not None:
            raise ValueError("Use the custom profile to specify weights.")
        return self

    def resolved(self):
        return self.weights if self.weights is not None else dict(zip(DIMENSIONS, PROFILES[self.profile]))


class Candidate(StrictModel):
    strategy_id: Hash
    experiment_id: Hash
    simulation_id: Hash | None = None
    scenario: Identifier | None = None

    @model_validator(mode="after")
    def paired(self):
        if (self.simulation_id is None) != (self.scenario is None):
            raise ValueError("Specify both the simulation and scenario, or neither.")
        return self


class Allocation(StrictModel):
    strategy_id: Hash
    capital_weight: Unit
    risk_multiplier: Unit = Decimal(1)


Regime = Literal["low-vol/up", "low-vol/down", "low-vol/flat", "high-vol/up", "high-vol/down", "high-vol/flat"]


class Policy(StrictModel):
    """A predeclared entry router. Unmapped conditions are cash."""

    version: Literal["mimir-regime-routing/1"] = "mimir-regime-routing/1"
    frozen_before: Timestamp
    routes: dict[Regime, Hash | Literal["no-trade"]]


class Evaluation(StrictModel):
    version: Literal["mimir-governance/1"] = VERSION
    candidates: Annotated[list[Candidate], Field(min_length=1, max_length=6)]
    profile: BrokerProfile | Literal["fictional-micro-usd", "fictional-standard-usd"] = "fictional-micro-usd"
    balance: Balance
    scoring: Scoring = Field(default_factory=Scoring)
    gates: Gates = Field(default_factory=Gates)
    allocations: Annotated[list[Allocation], Field(max_length=6)] = Field(default_factory=list)
    policy: Policy | None = None

    @model_validator(mode="after")
    def validate_members(self):
        ids = {item.strategy_id for item in self.candidates}
        if len(ids) != len(self.candidates):
            raise ValueError("Each strategy may appear once.")
        members = {item.strategy_id for item in self.allocations}
        if (len(members) != len(self.allocations) or not members <= ids
                or sum(item.capital_weight for item in self.allocations) > 1):
            raise ValueError("Allocations must be unique candidate sleeves with total weight at most 100%.")
        if self.policy and any(value != "no-trade" and value not in members for value in self.policy.routes.values()):
            raise ValueError("Policy routes must point to allocated strategies or no-trade.")
        return self


class Qualification(StrictModel):
    dataset_id: Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")]
    snapshot_sha256: Hash
    rights_reference: Label
    quality_reference: Label
