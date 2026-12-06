"""Relative multi-objective selection using training and validation exclusively."""

from collections import Counter
from decimal import Decimal

from core.execution.engine import wire
from core.execution.models import PROFILES


def metric(result, name):
    value = result.get("metrics", {}).get(name)
    return Decimal(value) if value is not None else None


def rejects(result, score):
    if "error" in result:
        return ["execution_error"]
    reasons = []
    if result["metrics"]["closed_trades"] < score.min_trades:
        reasons.append("insufficient_closed_trades")
    if result["liquidated"]:
        reasons.append("liquidated")
    expectancy = metric(result, "expectancy")
    factor = metric(result, "profit_factor")
    if expectancy is None or expectancy <= 0:
        reasons.append("nonpositive_or_undefined_expectancy")
    if factor is None or factor < score.min_profit_factor:
        reasons.append("profit_factor_below_threshold_or_undefined")
    if metric(result, "max_drawdown_fraction") > score.max_drawdown:
        reasons.append("drawdown_above_threshold")
    return reasons


def mean(values):
    return sum(values, Decimal(0)) / len(values) if values else None


def candidate_task(fold, phase, row, bounds, **settings):
    return {"fold": fold, "phase": phase, "candidate": row["key"], "strategy": row["strategy"],
            "bounds": bounds, **settings}


def selection_jobs(spec, candidates, folds):
    cost = next(stress for stress in spec.stresses if (
        stress.spread > 1 or stress.commission > 1 or stress.slippage > 1 or stress.extra_slippage_usd))
    jobs = []
    for index, fold in enumerate(folds):
        for row in candidates:
            if "key" not in row:
                continue
            jobs.extend([
                candidate_task(index, "train", row, fold["train"]),
                candidate_task(index, "validation", row, fold["validation"]),
                candidate_task(index, "validation_cost", row, fold["validation"], stress=wire(cost.model_dump())),
            ])
    return jobs


def neighbors(candidates, row):
    return [candidate for candidate in candidates if "key" in candidate and
            sum(abs(a - b) for a, b in zip(candidate["coordinates"], row["coordinates"])) == 1]


def build_selection(spec, history, folds, results):
    candidates = [row for row in history if "key" in row]
    by_key = {(task["fold"], task["phase"], task["candidate"]): result for task, result in results}
    comparison = {row["key"]: {"key": row["key"], "parameters": row["parameters"], "folds": []} for row in candidates}
    winners = []
    for i in range(len(folds)):
        eligible = []
        for row in comparison.values():
            key = row["key"]
            train, validation, stressed = (by_key[i, phase, key] for phase in ("train", "validation", "validation_cost"))
            expectancy = metric(validation, "expectancy")
            stressed_expectancy = metric(stressed, "expectancy")
            degradation = ((expectancy - stressed_expectancy) / expectancy
                           if expectancy is not None and expectancy > 0 and stressed_expectancy is not None else None)
            errors = ["train:" + reason for reason in rejects(train, spec.score)]
            errors.extend("validation:" + reason for reason in rejects(validation, spec.score))
            if degradation is None or degradation > spec.score.max_cost_degradation or rejects(stressed, spec.score):
                errors.append("validation_cost_fragility")
            if any(metric(validation, objective) is None for objective in spec.score.objectives):
                errors.append("undefined_ranking_objective")
            fold = {"fold": i, "train_expectancy": metric(train, "expectancy"), "validation_expectancy": expectancy,
                    "cost_degradation": degradation, "rejections": errors, "rank_score": None}
            row["folds"].append(fold)
            if not errors:
                eligible.append((key, validation, fold))
        for key, result, fold in eligible:
            votes = []
            for objective in spec.score.objectives:
                direction = -1 if objective == "max_drawdown_fraction" else 1
                value = metric(result, objective) * direction
                peers = [metric(other, objective) * direction for other_key, other, _ in eligible if other_key != key]
                votes.append(mean([Decimal(1) if value > peer else Decimal("0.5") if value == peer else Decimal(0)
                                   for peer in peers]) if peers else Decimal("0.5"))
            fold["rank_score"] = mean(votes)
        winners.append(min(eligible, key=lambda item: (-item[2]["rank_score"], item[0]))[0] if eligible else None)
    for row in comparison.values():
        scores = [fold["rank_score"] or Decimal(0) for fold in row["folds"]]
        stability = Decimal(sum(not fold["rejections"] for fold in row["folds"])) / len(folds)
        positive_fraction = Decimal(sum(fold["validation_expectancy"] is not None and
                                        fold["validation_expectancy"] > 0 for fold in row["folds"])) / len(folds)
        row.update(score=mean(scores), stability=stability, positive_fraction=positive_fraction,
                   eligible=stability >= spec.score.min_parameter_stability and
                   positive_fraction >= spec.score.min_positive_fraction)
    ordered = sorted(comparison.values(), key=lambda row: (not row["eligible"], -row["score"], row["key"]))
    finalist = ordered[0]["key"] if ordered[0]["eligible"] else None
    focus = next((row for row in candidates if row["key"] == finalist), None)
    adjacent = neighbors(candidates, focus) if focus else []
    plateau = [item for item in adjacent if comparison[item["key"]]["eligible"] and
               comparison[item["key"]]["score"] >= comparison[finalist]["score"] * Decimal("0.8")]
    return wire({"finalist": finalist, "fold_winners": winners, "comparison": ordered,
                 "winner_counts": dict(Counter(winner for winner in winners if winner)),
                 "neighbor_count": len(adjacent), "resilient_neighbors": len(plateau),
                 "isolated_optimum": not plateau if adjacent else None})


def diagnostics_jobs(spec, history, folds, selection):
    by_key = {row["key"]: row for row in history if "key" in row}
    jobs = []
    finalist = selection["finalist"]
    for index, key in enumerate(selection["fold_winners"]):
        bounds = folds[index]["test"]
        if index == len(folds) - 1 and finalist and finalist != key:
            jobs.append(candidate_task(index, "test_finalist", by_key[finalist], bounds))
        if not key:
            continue
        row = by_key[key]
        jobs.append(candidate_task(index, "test", row, bounds, regimes=True))
        jobs.extend(candidate_task(index, "test_stress:" + stress.name, row, bounds, stress=wire(stress.model_dump()))
                    for stress in spec.stresses)
        jobs.extend(candidate_task(index, "test_session:" + session, row, bounds, session=session)
                    for session in ("london", "new_york", "overlap"))
        jobs.extend(candidate_task(index, f"test_balance:{profile}:{balance}", row, bounds,
                                   balance=balance, profile_override=profile)
                    for profile in PROFILES for balance in ("10", "50", "100", "1000"))
        jobs.extend(candidate_task(index, "test_perturb:" + adjacent["key"][:12], adjacent, bounds)
                    for adjacent in neighbors(history, row)[:2])
    return jobs


def out_of_sample(spec, selection, history):
    base = []
    finalist = selection["finalist"]
    final_test = next((result for task, result in history if task["candidate"] == finalist and
                       task["fold"] == spec.windows.folds - 1 and
                       task["phase"] in ("test", "test_finalist")), None)
    finalist_test_passed = (final_test is not None and not rejects(final_test, spec.score)) if finalist else None
    for task, result in history:
        if task["phase"] != "test":
            continue
        fold, key = task["fold"], task["candidate"]
        selected = next(row for row in selection["comparison"] if row["key"] == key)["folds"][fold]
        expectancy = metric(result, "expectancy")
        costs = [stress for stress in spec.stresses if (
            stress.spread > 1 or stress.commission > 1 or stress.slippage > 1 or stress.extra_slippage_usd)]
        notes = rejects(result, spec.score)
        for stress in costs:
            stressed = next(item for job, item in history if job["fold"] == fold and
                            job["phase"] == "test_stress:" + stress.name)
            stressed_expectancy = metric(stressed, "expectancy")
            if (expectancy is None or expectancy <= 0 or stressed_expectancy is None or
                    (expectancy - stressed_expectancy) / expectancy > spec.score.max_cost_degradation or
                    rejects(stressed, spec.score)):
                notes.append("test_cost_fragility:" + stress.name)
        base.append({"fold": fold, "candidate": key, "train_expectancy": selected["train_expectancy"],
                     "validation_expectancy": selected["validation_expectancy"], "test_expectancy": expectancy,
                     "rejections": notes})
    passed = sum(not item["rejections"] for item in base)
    consistency = Decimal(passed) / spec.windows.folds
    reasons = []
    if not selection["finalist"]:
        reasons.append("no_stable_development_candidate")
    if consistency < spec.score.min_positive_fraction:
        reasons.append("insufficient_out_of_sample_consistency")
    if finalist and not finalist_test_passed:
        reasons.append("finalist_failed_last_chronological_test")
    if selection["isolated_optimum"] is True:
        reasons.append("isolated_validation_optimum")
    return wire({"folds": base, "pass_fraction": consistency, "finalist_last_test_passed": finalist_test_passed,
                 "rejections": reasons,
                 "positive_test_folds": sum(item["test_expectancy"] is not None and
                                            item["test_expectancy"] > 0 for item in base)})
