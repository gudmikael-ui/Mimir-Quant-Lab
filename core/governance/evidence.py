"""Rebuild pinned out-of-sample evidence without reading holdout outputs."""

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from core.execution.engine import ZERO, wire
from core.execution.tape import ExecutionError, check_budget
from core.governance.analytics import gate_results, net_returns, scores
from core.monte_carlo.store import MonteCarlo
from core.optimization.design import quote_slices
from core.optimization.evaluate import _evaluate, classify_regimes, evaluate
from core.optimization.schema import Experiment
from core.optimization.store import Optimizer, verified
from core.research.analytics import summarize
from core.research.runner import digest, evaluate_tape
from core.research.schema import Strategy

MAX_QUOTE_WORK = 400_000


@dataclass
class Fold:
    bounds: list
    tape: list
    warmup: list
    regimes: list
    actions: list
    marks: list
    ledger: object


@dataclass
class Evidence:
    row: dict
    folds: list[Fold]
    request: object
    data: dict


def read_development(store, key):
    optimizer = Optimizer(store)
    with optimizer.connection() as db:
        row = db.execute("""SELECT manifest, final, final_hash FROM experiments
                            WHERE id=? AND status='complete'""", (key,)).fetchone()
        if row is None:
            raise ValueError("Select a completed walk-forward experiment.")
        return verified(row["manifest"], key), verified(row["final"], row["final_hash"]), row["final_hash"]


def risk_bounds(store, candidate, pin, request):
    if not candidate.simulation_id:
        return None, None, None, None, "missing_monte_carlo"
    state = MonteCarlo(store).get(candidate.simulation_id)
    manifest = state["manifest"]
    origin = manifest["source"]
    scenario = next((item for item in manifest["spec"]["scenarios"] if item["name"] == candidate.scenario), None)
    if (state["status"] != "complete" or origin.get("experiment_id") != candidate.experiment_id
            or origin.get("development_sha256") != pin or origin["kind"] != "walk_forward_fold_tests"
            or manifest["spec"]["method"] == "permutation" or manifest["sample_size"] < 30
            or Decimal(manifest["spec"]["confidence"]) < Decimal("0.95")):
        return None, None, None, None, "unmatched_monte_carlo_source"
    stops = {"spread": "1", "commission": "1", "financing": "1", "extra_slippage_usd": "0",
             "delay_events": 0, "expectancy_drag_r": "0", "loss_cluster": "0", "loss_gap_usd": "0"}
    sizing = request.strategy.risk
    if (scenario is None or scenario["profile"] != wire(request.profile.model_dump())
            or Decimal(scenario["balance"]) != request.initial_balance
            or scenario["stress"] != stops or scenario["sizing"] != sizing.sizing
            or Decimal(scenario["risk"]) != sizing.amount or not scenario["compounding"]
            or Decimal(scenario["depletion_floor"]) != 0):
        return None, None, None, None, "unmatched_monte_carlo_scenario"
    result = next(item for item in state["result"]["scenarios"] if item["name"] == candidate.scenario)
    return (Decimal(str(result["depletion"]["wilson_interval"][1])),
            Decimal(str(result["liquidation"]["wilson_interval"][1])),
            1 - Decimal(str(result["infeasible"]["wilson_interval"][1])), manifest["spec"]["horizon"], state["result_sha256"])


def feasibility(research, ledger):
    orders = sum(action["action"] == "submit" and not action.get("reduce_position") for action in research.actions)
    orders += sum(skip["reason"] != "stop_warmup" for skip in research.skips)
    accepted = len({item["order_id"] for item in ledger.ledger if item["kind"] == "entry"})
    return accepted, orders


def missing_minutes(tape):
    return sum(max(0, right.ts // 60_000_000 - left.ts // 60_000_000 - 1)
               for left, right in zip(tape, tape[1:]))


def cost_cases(plan):
    return [stress for stress in plan.stresses if stress.spread > 1 or stress.commission > 1
            or stress.slippage > 1 or stress.extra_slippage_usd]


def collect(store, registry, registration, candidate, spec, profile, work):
    manifest, development, pin = read_development(store, candidate.experiment_id)
    plan = Experiment.model_validate(manifest["spec"])
    strategy = Strategy.model_validate(registration["strategy"])
    key = digest(strategy.model_dump())
    request = plan.research.model_copy(update={"strategy": strategy, "profile": profile, "initial_balance": spec.balance})
    replay_plan = plan.model_copy(update={"research": request})
    chosen = [item for item in development["history"] if item["task"]["phase"] == "test"
              and item["task"]["candidate"] == key and "error" not in item["result"]]
    complete = len(chosen) == len(manifest["folds"])
    qualified = registry.qualification(request.dataset_id, request.snapshot_sha256)
    if manifest["data"]["synthetic"]:
        qualified = None
    if chosen:
        metadata, quotes = Optimizer(store).load_quotes(plan)
        times = [quote.ts for quote in quotes]
    else:
        metadata = manifest["data"]
        quotes = times = []
    folds = []
    drawdowns, cost_degradation, net = [], [], []
    regime_totals = defaultdict(lambda: [0, ZERO])
    rejects = []
    fills = attempts = trades = gap_count = 0
    stress_cases = cost_cases(plan)
    for item in chosen:
        check_budget()
        task = item["task"]
        warm, left, right = quote_slices(times, task["bounds"], plan.windows.warmup_minutes)
        work[0] += (right - warm) * (3 + len(stress_cases))
        if work[0] > MAX_QUOTE_WORK:
            raise ValueError("Governance exceeds its quote-visit budget. Use fewer candidates or smaller experiments.")
        tape, warmup = quotes[left:right], quotes[warm:left]
        gap_count += missing_minutes(tape)
        if any(cur.ts - prev.ts > profile.max_quote_gap_seconds * 1_000_000 for prev, cur in zip(tape, tape[1:])):
            rejects.append({"fold": task["fold"], "reason": "target_profile_quote_gap"})
            continue
        baseline = _evaluate(plan, quotes, times, {**task, "strategy": wire(strategy.model_dump())})
        if baseline["ledger_sha256"] != item["result"]["ledger_sha256"]:
            raise ValueError("Pinned fold ledger is inconsistent with replay.")
        try:
            ledger, research, marks = evaluate_tape(request, profile, tape, warmup=warmup)
        except ExecutionError as exc:
            if "budget" in str(exc).lower():
                raise
            rejects.append({"fold": task["fold"], "reason": str(exc)})
            continue
        regimes = classify_regimes(quotes[warm:right])
        folds.append(Fold(task["bounds"], tape, warmup, regimes, research.actions, marks, ledger))
        metrics, positions, _ = summarize(ledger, marks, research.risk_by_position, spec.balance)
        fills_count, attempts_count = feasibility(research, ledger)
        fills += fills_count
        attempts += attempts_count
        trades += metrics["closed_trades"]
        drawdowns.append(metrics["max_drawdown_fraction"])
        net.append(metrics["net_pnl"])
        for trade in positions:
            if trade["status"] != "closed":
                continue
            entry = next(event for event in ledger.ledger if event["kind"] == "entry" and
                         event["position_id"] == trade["position_id"])
            index = bisect_right(regimes, ((entry["ts_us"], entry["sequence"]), "~")) - 1
            label = regimes[index][1] if index >= 0 else "warmup"
            regime_totals[label][0] += 1
            regime_totals[label][1] += trade["net_booked_pnl"]
        for stress in stress_cases:
            stressed = evaluate(replay_plan, quotes, times, {**task, "strategy": wire(strategy.model_dump()),
                                    "stress": wire(stress.model_dump()), "regimes": False})
            if "error" in stressed or metrics["net_pnl"] <= 0:
                cost_degradation.append(None)
            else:
                cost_degradation.append(max(ZERO, (metrics["net_pnl"] - Decimal(stressed["metrics"]["net_pnl"]))
                                             / metrics["net_pnl"]))
    returns = net_returns([(fold.bounds, fold.marks, spec.balance) for fold in folds],
                          profile.max_quote_gap_seconds * 1_000_000)
    if candidate.simulation_id and (profile != plan.research.profile or spec.balance != plan.research.initial_balance):
        depletion, liquidation, simulated_feasibility, risk_horizon = None, None, None, None
        risk_pin = "monte_carlo_source_replay_profile_mismatch"
    else:
        depletion, liquidation, simulated_feasibility, risk_horizon, risk_pin = risk_bounds(store, candidate, pin, request)
    observed_feasibility = Decimal(fills) / attempts if attempts else None
    coverage = [values for name, values in regime_totals.items() if name != "warmup" and values[0] >= 2]
    # Six predeclared regimes. Missing regimes do not contribute to adaptability.
    normalized = {
        "days": returns["observed_days"], "trades": trades, "drawdown": max(drawdowns, default=None),
        "geo": returns["geometric_daily"], "valid_returns": returns["invalid_days"] == 0 and bool(returns["observed_days"]),
        "depletion": depletion, "liquidation": liquidation, "risk_horizon": risk_horizon,
        "feasibility": min(observed_feasibility, simulated_feasibility)
        if observed_feasibility is not None and simulated_feasibility is not None else None,
        "consistency": Decimal(sum(value > 0 for value in net)) / len(manifest["folds"]),
        "cost_degradation": max(cost_degradation) if cost_degradation and None not in cost_degradation else None,
        "missing_minutes": gap_count, "qualified": bool(qualified),
        "complete": complete and len(folds) == len(manifest["folds"]) and not development["out_of_sample"]["rejections"],
        "no_realized_breach": bool(folds) and all(not fold.ledger.liquidated and
                            all(mark["equity"] > 0 for mark in fold.marks) for fold in folds),
        "adaptability": Decimal(sum(value[1] > 0 for value in coverage)) / 6 if coverage else None,
    }
    gates = gate_results(normalized, spec.gates)
    row = {
        "strategy_id": candidate.strategy_id, "name": strategy.name, "eligible": all(gate["passed"] for gate in gates),
        "scores": scores(normalized, spec.scoring), "gates": gates, "metrics": normalized, "returns": returns,
        "synthetic": manifest["data"]["synthetic"], "instrument": manifest["data"]["instrument"],
        "data": {**metadata, "qualification": qualified}, "development_sha256": pin,
        "experiment_id": candidate.experiment_id, "monte_carlo_result": risk_pin, "replayed_folds": len(folds),
        "development_rejections": development["out_of_sample"]["rejections"], "replay_rejections": rejects,
        "regimes": {name: {"closed_trades": v[0], "net_booked_pnl": v[1]} for name, v in regime_totals.items()},
        "entry_attempts": attempts, "filled_entries": fills, "oos_net_pnl": sum(net, ZERO),
        "observed_execution_feasibility": observed_feasibility,
    }
    return Evidence(row, folds, request, metadata)
