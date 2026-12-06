"""Chronological folds and deterministic candidate generation."""

from bisect import bisect_left
from copy import deepcopy
from decimal import Decimal
from math import prod
from hashlib import sha256

from pydantic import ValidationError

from core.data.quote_import import iso_utc, parse_timestamp
from core.execution.engine import wire
from core.execution.models import PROFILES
from core.research.runner import digest
from core.research.schema import Strategy

MINUTE = 60_000_000
COMPARE = {"lt": Decimal.__lt__, "lte": Decimal.__le__, "gt": Decimal.__gt__, "gte": Decimal.__ge__}


def normalized(spec):
    payload = wire(spec.model_dump())
    research = payload["research"]
    if isinstance(spec.research.profile, str):
        research["profile"] = wire(PROFILES[spec.research.profile].model_dump())
    for field in ("start", "end"):
        research[field] = iso_utc(parse_timestamp(research[field]))
    payload["dimensions"].sort(key=lambda row: row["path"])
    payload["constraints"].sort(key=lambda row: (row["left"], row["op"], row["right"]))
    payload["score"]["objectives"].sort()
    if spec.search == "grid":
        payload.update(seed=0, trials=10)
    return payload


def sampled_indices(cardinality, trials, seed):
    # Partial Fisher–Yates over an implicit range, using a version-stable hash stream.
    remaining = cardinality
    swaps = {}
    for counter in range(min(cardinality, trials)):
        draw = int.from_bytes(sha256(f"{seed}:{counter}".encode("ascii")).digest(), "big") % remaining
        yield swaps.get(draw, draw)
        remaining -= 1
        swaps[draw] = swaps.get(remaining, remaining)


def candidates(spec):
    dims = spec.dimensions
    cardinality = prod(dim.size for dim in dims)
    if spec.search == "grid" and cardinality > 120:
        raise ValueError("Grid exceeds 120 raw combinations. Narrow the grid or use seeded search.")
    samples = (range(cardinality) if spec.search == "grid"
               else sampled_indices(cardinality, spec.trials, spec.seed))
    base = wire(spec.research.strategy.model_dump())
    by_id = {indicator["id"]: index for index, indicator in enumerate(base["indicators"])}
    targets = []
    for dim in dims:
        parts = dim.path.split(".")
        if parts[0] == "risk":
            targets.append(("risk", parts[1]))
            continue
        idx = by_id.get(parts[1])
        if idx is None:
            raise ValueError("Parameter path refers to a missing indicator.")
        kind, field = base["indicators"][idx]["kind"], parts[2]
        applicable = (
            kind == "macd" if field in ("fast", "slow", "signal") else kind == "bollinger" if field == "deviations"
            else kind not in ("macd", "opening_high", "opening_low")
        )
        if not applicable:
            raise ValueError("Parameter path refers to an unused indicator setting.")
        if field != "deviations" and any(value % 1 for value in (dim.start, dim.stop, dim.step)):
            raise ValueError("Indicator periods require integer parameter ranges.")
        targets.append(("indicators", idx, field))
    seen = set()
    history = []
    for number in samples:
        coordinates = []
        index = number
        for dim in reversed(dims):
            index, coordinate = divmod(index, dim.size)
            coordinates.insert(0, coordinate)
        values = {dim.path: dim.start + coordinate * dim.step
                  for dim, coordinate in zip(dims, coordinates)}
        row = {"trial": len(history), "parameters": wire(values), "coordinates": coordinates}
        history.append(row)
        if any(not COMPARE[rule.op](values[rule.left], values[rule.right]) for rule in spec.constraints):
            row["rejected"] = "constraint"
            continue
        config = deepcopy(base)
        for target, value in zip(targets, values.values()):
            container = config[target[0]] if len(target) == 2 else config[target[0]][target[1]]
            field = target[-1]
            container[field] = int(value) if field in ("period", "fast", "slow", "signal") else wire(value)
        try:
            strategy = wire(Strategy.model_validate(config).model_dump())
        except ValidationError:
            row["rejected"] = "strategy_schema"
            continue
        key = digest(strategy)
        if key in seen:
            row.update(rejected="equivalent", duplicate_of=key)
        else:
            row.update(key=key, strategy=strategy)
            seen.add(key)
    return history, cardinality


def chronological_windows(spec):
    plan = spec.windows
    start, end = parse_timestamp(spec.research.start), parse_timestamp(spec.research.end) + 1
    shift = (plan.validation_minutes + plan.test_minutes + 2 * plan.purge_minutes + plan.embargo_minutes) * MINUTE
    holdout = [end - 1 - plan.holdout_minutes * MINUTE, end]
    folds = []
    for index in range(plan.folds):
        left, cutoff = start + index * shift, start + index * shift + plan.train_minutes * MINUTE
        validation = cutoff + plan.purge_minutes * MINUTE
        test = validation + (plan.validation_minutes + plan.purge_minutes) * MINUTE
        folds.append({"train": [start if plan.mode == "anchored" else left, cutoff],
                      "validation": [validation, validation + plan.validation_minutes * MINUTE],
                      "test": [test, test + plan.test_minutes * MINUTE]})
    if folds[-1]["test"][1] + plan.embargo_minutes * MINUTE > holdout[0]:
        raise ValueError("Window is too short for the selected folds, gaps and reserved holdout.")
    return folds, holdout


def quote_slices(times, bounds, warmup_minutes):
    start, end = bounds
    left, right = bisect_left(times, start), bisect_left(times, end)
    warm = bisect_left(times, start - warmup_minutes * MINUTE)
    return warm, left, right


def budget_experiment(spec, history, folds, holdout, times):
    count = sum("key" in candidate for candidate in history)
    if count < 2:
        raise ValueError("At least two distinct valid configurations are required.")
    cost_count = 3  # train, validation, and a predeclared validation cost stress
    diagnostic_count = 1 + len(spec.stresses) + 3 + 8 + 2  # fold test, stresses, sessions, wallets, neighbors
    evaluations = count * len(folds) * cost_count + len(folds) * diagnostic_count + 2  # finalist and holdout
    visits = 0
    for index, group in enumerate([*folds, {"holdout": holdout}]):
        for name, bounds in group.items():
            warm, left, right = quote_slices(times, bounds, spec.windows.warmup_minutes)
            if right - left < 3:
                raise ValueError(f"Insufficient observed quotes in a {name} window.")
            multiplier = {"train": count, "validation": 2 * count, "test": diagnostic_count, "holdout": 1}[name]
            extra = int(name in ("test", "holdout"))  # Regime classification on baseline and holdout.
            extra += int(name == "test" and index == len(folds) - 1)  # Possible fixed finalist.
            visits += (multiplier + extra) * (right - warm)
    if evaluations > spec.max_evaluations or visits > spec.max_quote_visits:
        raise ValueError(f"Plan needs at most {evaluations} evaluations and {visits} quote visits. Raise budget or narrow the plan.")
    return {"max_evaluations": evaluations, "max_quote_visits": visits}
