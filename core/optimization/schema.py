"""Bounded, allowlisted optimization plans."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from core.execution.models import Identifier, Positive, StrictModel
from core.research.schema import ResearchRequest

VERSION = "mimir-optimization/1"
Count = Annotated[int, Field(strict=True, ge=1, le=10000)]
Minutes = Annotated[int, Field(strict=True, ge=0, le=525600)]

Metric = Literal["expectancy", "profit_factor", "max_drawdown_fraction", "sharpe", "sortino"]


class Dimension(StrictModel):
    path: Annotated[str, Field(pattern=r"^(risk\.(amount|stop_distance|reward_to_risk|daily_loss_fraction|max_exposure_fraction)|indicators\.[a-zA-Z0-9_-]{1,48}\.(period|fast|slow|signal|deviations))$")]
    start: Positive
    stop: Positive
    step: Positive

    @model_validator(mode="after")
    def check_range(self):
        if self.stop < self.start or (self.stop - self.start) % self.step or self.size > 30:
            raise ValueError("A parameter range needs 1–30 aligned values.")
        return self

    @property
    def size(self):
        return int((self.stop - self.start) / self.step) + 1


class Constraint(StrictModel):
    left: str
    op: Literal["lt", "lte", "gt", "gte"]
    right: str


class Stress(StrictModel):
    name: Identifier
    spread: Annotated[Positive, Field(ge=1, le=10)] = Field(default="1", validate_default=True)
    commission: Annotated[Positive, Field(ge=1, le=10)] = Field(default="1", validate_default=True)
    slippage: Annotated[Positive, Field(ge=1, le=10)] = Field(default="1", validate_default=True)
    extra_slippage_usd: Annotated[Positive, Field(le=25)] | None = None
    delay: Annotated[int, Field(strict=True, ge=0, le=20)] = 0


class WindowPlan(StrictModel):
    mode: Literal["rolling", "anchored"]
    train_minutes: Count
    validation_minutes: Count
    test_minutes: Count
    holdout_minutes: Count
    warmup_minutes: Minutes = 120
    purge_minutes: Minutes = 0
    embargo_minutes: Minutes = 0
    folds: Annotated[int, Field(strict=True, ge=2, le=6)] = 2


class Score(StrictModel):
    min_trades: Annotated[int, Field(strict=True, ge=2, le=100)] = 5
    max_drawdown: Annotated[Positive, Field(le=5)] = Field(default="0.25", validate_default=True)
    min_profit_factor: Annotated[Positive, Field(le=100)] = Field(default="1", validate_default=True)
    min_positive_fraction: Annotated[Positive, Field(le=1)] = Field(default="0.5", validate_default=True)
    max_cost_degradation: Annotated[Positive, Field(le=10)] = Field(default="0.5", validate_default=True)
    min_parameter_stability: Annotated[Positive, Field(le=1)] = Field(default="0.5", validate_default=True)
    objectives: Annotated[list[Metric], Field(min_length=2, max_length=5)] = [
        "expectancy", "profit_factor", "max_drawdown_fraction",
    ]

    @model_validator(mode="after")
    def check_objectives(self):
        if len(set(self.objectives)) != len(self.objectives):
            raise ValueError("Ranking objectives must be distinct.")
        return self


class Experiment(StrictModel):
    version: Literal["mimir-optimization/1"] = VERSION
    research: ResearchRequest
    windows: WindowPlan
    search: Literal["grid", "random"] = "grid"
    seed: Annotated[int, Field(strict=True, ge=0, le=4_294_967_295)] = 0
    dimensions: Annotated[list[Dimension], Field(min_length=1, max_length=4)]
    constraints: Annotated[list[Constraint], Field(max_length=8)] = []
    trials: Annotated[int, Field(strict=True, ge=2, le=30)] = 10
    max_evaluations: Annotated[int, Field(strict=True, ge=10, le=500)] = 150
    max_quote_visits: Annotated[int, Field(strict=True, ge=100, le=3_000_000)] = 500_000
    score: Score = Field(default_factory=Score)
    stresses: Annotated[list[Stress], Field(min_length=1, max_length=4)] = [
        Stress(name="costs", spread="1.5", commission="2", slippage="2", extra_slippage_usd="0.02"),
        Stress(name="delay", delay=2),
    ]

    @model_validator(mode="after")
    def valid_plan(self):
        paths = {dimension.path for dimension in self.dimensions}
        if len(paths) != len(self.dimensions):
            raise ValueError("Parameter paths must be unique.")
        if any(item.left not in paths or item.right not in paths for item in self.constraints):
            raise ValueError("Constraints must name two tuned dimensions.")
        if len({item.name for item in self.stresses}) != len(self.stresses):
            raise ValueError("Stress names must be unique.")
        if not any(item.spread > 1 or item.commission > 1 or item.slippage > 1 or item.extra_slippage_usd
                   for item in self.stresses):
            raise ValueError("Provide at least one trading-cost stress.")
        return self
