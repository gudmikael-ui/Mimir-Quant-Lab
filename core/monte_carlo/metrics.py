"""Empirical path distributions and Monte Carlo sampling intervals."""

from statistics import NormalDist

import numpy as np

from core.execution.models import PROFILES
from core.monte_carlo.engine import FIELDS, fan_steps

QUANTILES = [0.05, 0.25, 0.5, 0.75, 0.95]


def describe(values):
    if not len(values):
        return None
    return {"mean": float(np.mean(values)), "quantiles": np.quantile(values, QUANTILES).tolist(),
            "min": float(np.min(values)), "max": float(np.max(values))}


def histogram(values):
    if np.min(values) == np.max(values):
        point = float(values[0])
        return {"edges": [point, point], "counts": [len(values)]}
    counts, edges = np.histogram(values, bins=24)
    return {"edges": edges.tolist(), "counts": counts.tolist()}


def estimate(events, confidence):
    n = len(events)
    hits = int(np.count_nonzero(events))
    probability = hits / n
    z = NormalDist().inv_cdf((1 + confidence) / 2)
    adjust = 1 + z * z / n
    center = (probability + z * z / (2 * n)) / adjust
    radius = z * (probability * (1 - probability) / n + z * z / (4 * n * n)) ** 0.5 / adjust
    return {"events": hits, "probability": probability,
            "wilson_interval": [0.0 if not hits else max(0.0, center - radius),
                                1.0 if hits == n else min(1.0, center + radius)],
            "mc_standard_error": (probability * (1 - probability) / n) ** 0.5}


def loss_tail(loss, confidence):
    worst = np.sort(loss)[::-1]
    tail_mass = round(len(worst) * (1 - confidence), 10)
    whole = int(tail_mass)
    edge = min(int(np.ceil(tail_mass)) - 1, len(worst) - 1)
    tail_total = np.sum(worst[:whole]) + (tail_mass - whole) * worst[min(whole, len(worst) - 1)]
    return {"value_at_risk": float(worst[edge]), "expected_shortfall": float(tail_total / tail_mass)}


def summarize(scenario, spec, observations):
    values = {field: observations[:, index] for index, field in enumerate(FIELDS)}
    confidence = float(spec.confidence)
    terminal, drawdown = values["terminal"], values["drawdown"]
    executed = values["executed"]
    rejected = values["rejected"]
    profile = PROFILES[scenario.profile] if isinstance(scenario.profile, str) else scenario.profile
    return {
        "name": scenario.name, "account_currency": profile.account_currency, "starting_equity": float(scenario.balance),
        "terminal_equity": describe(terminal), "terminal_histogram": histogram(terminal),
        "maximum_drawdown": describe(drawdown), "drawdown_histogram": histogram(drawdown),
        "exceeds_drawdown": [{"threshold": float(level), **estimate(drawdown >= float(level), confidence)}
                             for level in sorted(spec.drawdowns)],
        "depletion": estimate(values["depleted"], confidence),
        "liquidation": estimate(values["liquidated"], confidence),
        "target": estimate(values["target"], confidence) if scenario.target else None,
        "target_time_conditional": describe(values["first_target"][values["first_target"] >= 0]),
        "depletion_time_conditional": describe(values["first_depletion"][values["first_depletion"] >= 0]),
        "liquidation_time_conditional": describe(values["first_liquidation"][values["first_liquidation"] >= 0]),
        "losing_streak": describe(values["streak"]), "time_underwater": describe(values["underwater"]),
        "completed_recovery_duration": describe(values["recovery"][values["recovery"] > 0]),
        "ends_underwater": estimate(values["unrecovered"] > 0, confidence),
        "terminal_underwater_duration_conditional": describe(values["unrecovered"][values["unrecovered"] > 0]),
        "infeasible": estimate(rejected > 0, confidence), "no_execution": estimate(executed == 0, confidence),
        "executed_opportunities": int(executed.sum()), "rejected_opportunities": int(rejected.sum()),
        "feasibility": ("zero_risk_control" if not scenario.risk else "rejected_no_feasible_execution"
                        if not np.any(executed) else "some_infeasible_orders" if np.any(rejected) else "feasible_in_model"),
        "loss_tail": loss_tail(float(scenario.balance) - terminal, confidence),
        "fan": {"opportunities": fan_steps(spec.horizon), "percentiles": QUANTILES,
                "series": np.quantile(observations[:, len(FIELDS):], QUANTILES, axis=0).tolist()},
    }
