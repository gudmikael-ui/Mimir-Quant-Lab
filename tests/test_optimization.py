import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import sqlite3

import pytest

from core.data.quote_import import parse_timestamp
from core.data.quote_store import QuoteStore
from core.execution.tape import Quote
from core.optimization.design import candidates, chronological_windows, normalized, quote_slices
from core.optimization.evaluate import classify_regimes, evaluate
from core.optimization.schema import Experiment
from core.optimization.store import Optimizer
from core.research.runner import digest
from core.research.schema import Strategy
from core.research.signals import Signals, session_open

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "optimization_golden.json").read_text())
DAY = datetime(2024, 3, 25, 8, tzinfo=timezone.utc)
MINUTE = 60_000_000
STRATEGY = {"name": "synthetic-cross", "decision_timeframe": "1m", "indicators": [],
            "entry": [{"left": "close", "op": "cross_up", "right": "100"}],
            "risk": {"sizing": "fixed", "amount": "1.1", "stop": "fixed", "stop_distance": "1",
                     "reward_to_risk": "1", "max_exposure_fraction": "10", "daily_loss_fraction": "0.3"}}
PROFILE = {"name": "Fictional synthetic fixture", "min_lots": "1", "lot_step": "1", "contract_size": "1",
           "leverage": "10"}


@pytest.fixture
def repository(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMIR_MARKET_DATA_DIR", str(tmp_path / "market"))
    return QuoteStore(tmp_path / "market")


def payload(repository, *, fail_block=None, venue="golden", omit=()):
    path = repository.root.parent / "optimization.csv"
    block = GOLDEN["wins"] * 3 + GOLDEN["losses"]
    prices = sum([GOLDEN["losses"] * 4 if index == fail_block else block for index in range(6)], [])
    with path.open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["timestamp", "bid", "ask"])
        writer.writerows([(DAY + timedelta(minutes=i)).isoformat(), value, value]
                         for i, value in enumerate(prices) if i not in omit)
    data = repository.import_csv(path, instrument="XAUUSD", source="Synthetic", venue=venue, precision=3,
                                 source_ref="hand-calculated", synthetic=True)
    return {"research": {"dataset_id": data["id"], "snapshot_sha256": data["dataset_sha256"],
                         "start": data["start"], "end": data["end"], "profile": PROFILE,
                         "initial_balance": "1000", "strategy": STRATEGY},
            "windows": {"mode": "rolling", "train_minutes": 32, "validation_minutes": 32, "test_minutes": 32,
                        "holdout_minutes": 31, "warmup_minutes": 2, "folds": 2},
            "score": {"min_trades": 3, "min_positive_fraction": "1"},
            "dimensions": [{"path": "risk.amount", "start": "1.1", "stop": "1.2", "step": "0.1"}]}


def finish(optimizer, state):
    for _ in range(70):
        if state["status"] == "complete":
            return state
        state = optimizer.step(state["experiment_id"])
    pytest.fail("Experiment did not finish within its task budget.")


def test_split_sequence_purge_embargo_and_anchoring(repository):
    plan = payload(repository)
    plan["windows"].update(mode="anchored", train_minutes=20, validation_minutes=20, test_minutes=20,
                           purge_minutes=3, embargo_minutes=4)
    folds, holdout = chronological_windows(Experiment.model_validate(plan))
    initial = parse_timestamp(DAY.isoformat())
    assert folds[0]["train"] == [initial, initial + 20 * MINUTE]
    assert folds[0]["validation"] == [initial + 23 * MINUTE, initial + 43 * MINUTE]
    assert folds[0]["test"] == [initial + 46 * MINUTE, initial + 66 * MINUTE]
    assert folds[1]["train"] == [initial, initial + 70 * MINUTE]
    assert folds[1]["validation"][0] >= folds[0]["test"][1] + 4 * MINUTE
    assert holdout[0] > folds[1]["test"][1]
    plan["windows"]["mode"] = "rolling"
    rolling, _ = chronological_windows(Experiment.model_validate(plan))
    assert rolling[1]["train"][0] == initial + 50 * MINUTE
    times = [initial + index * MINUTE for index in range(80)]
    assert quote_slices(times, folds[0]["test"], 5) == (41, 46, 66)


def test_search_seed_constraints_budget_and_equivalent_plan(repository):
    plan = payload(repository)
    plan.update(search="random", seed=7, trials=3, dimensions=[
        {"path": "risk.stop_distance", "start": "1", "stop": "3", "step": "1"},
        {"path": "risk.reward_to_risk", "start": "1", "stop": "3", "step": "1"}],
        constraints=[{"left": "risk.stop_distance", "op": "lte", "right": "risk.reward_to_risk"}])
    spec = Experiment.model_validate(normalized(Experiment.model_validate(plan)))
    rows, cardinality = candidates(spec)
    assert cardinality == 9 and len(rows) == 3
    assert rows == candidates(spec)[0]
    assert rows != candidates(spec.model_copy(update={"seed": 8}))[0]
    assert any(row.get("rejected") == "constraint" for row in rows)
    standard = payload(repository)
    optimizer = Optimizer(repository)
    first = optimizer.start(Experiment.model_validate(standard))
    standard["seed"], standard["trials"] = 333, 11
    assert optimizer.start(Experiment.model_validate(standard))["experiment_id"] == first["experiment_id"]
    with pytest.raises(ValueError, match="Raise budget"):
        optimizer.start(Experiment.model_validate({**standard, "max_evaluations": 10}))


def test_golden_walk_forward_pause_resume_and_holdout(repository):
    optimizer = Optimizer(repository)
    spec = Experiment.model_validate(payload(repository))
    started = optimizer.start(spec)
    key = started["experiment_id"]
    assert digest(started["manifest"]) == key
    assert started["completed_jobs"] == 0 and "holdout" not in started
    with pytest.raises(ValueError, match="Complete"):
        optimizer.reveal(key)
    optimizer.step(key)
    assert optimizer.pause(key)["status"] == "paused"
    assert Optimizer(repository).get(key)["completed_jobs"] == 8
    result = finish(Optimizer(repository), optimizer.get(key))
    assert result["result"]["out_of_sample"]["rejections"] == []
    assert result["result"]["attempted_configurations"] == 2
    assert digest(result["result"]) == result["result_sha256"]
    base = [item["result"]["metrics"] for item in result["result"]["history"] if item["task"]["phase"] == "test"]
    assert len(base) == 2
    assert all({key: item[key] for key in GOLDEN["metrics"]} == GOLDEN["metrics"] for item in base)
    assert any(item["task"]["phase"] == "test_session:overlap" for item in result["result"]["history"])
    assert any(item["task"]["phase"] == "test_balance:fictional-standard-usd:50" for item in result["result"]["history"])
    alternate = spec.model_copy(update={"max_evaluations": 155})
    other = finish(optimizer, optimizer.start(alternate))
    assert other["cache_hits"] == other["completed_jobs"]
    revealed = optimizer.reveal(key)
    assert digest(revealed["holdout"]) == revealed["holdout_sha256"]
    assert optimizer.reveal(key) == revealed
    with pytest.raises(ValueError, match="previously revealed interval"):
        optimizer.reveal(other["experiment_id"])
    leaking = {**payload(repository), "windows": {**spec.windows.model_dump(), "holdout_minutes": 50, "train_minutes": 16,
                                                    "validation_minutes": 16, "test_minutes": 16}}
    with pytest.raises(ValueError, match="boundary already reserved"):
        optimizer.start(Experiment.model_validate(leaking))


def test_holdout_future_mutation_and_deliberate_overfit(repository):
    optimizer = Optimizer(repository)
    baseline = finish(optimizer, optimizer.start(Experiment.model_validate(payload(repository))))
    changed = finish(optimizer, optimizer.start(Experiment.model_validate(
        payload(repository, fail_block=5, venue="mutated-holdout"))))
    assert changed["experiment_id"] != baseline["experiment_id"]
    assert changed["result"]["selection"] == baseline["result"]["selection"]
    assert changed["result"]["history"] == baseline["result"]["history"]
    assert optimizer.reveal(changed["experiment_id"])["holdout"]["rejections"]
    gapped = finish(optimizer, optimizer.start(Experiment.model_validate(
        payload(repository, venue="gapped-holdout", omit=range(167, 175)))))
    assert gapped["result"]["history"] == baseline["result"]["history"]
    assert optimizer.reveal(gapped["experiment_id"])["holdout"]["rejections"] == ["execution_error"]
    overfit = finish(optimizer, optimizer.start(Experiment.model_validate(
        payload(repository, fail_block=4, venue="deliberately-overfit"))))
    assert overfit["result"]["selection"] == baseline["result"]["selection"]
    assert "insufficient_out_of_sample_consistency" in overfit["result"]["out_of_sample"]["rejections"]
    with pytest.raises(ValueError, match="remains sealed"):
        optimizer.reveal(overfit["experiment_id"])


def test_cache_integrity_rejects_modified_result(repository):
    optimizer = Optimizer(repository)
    first = optimizer.start(Experiment.model_validate(payload(repository)))
    optimizer.step(first["experiment_id"])
    with sqlite3.connect(optimizer.path) as db:
        db.execute("UPDATE cache SET result = '{}'")
    with pytest.raises(ValueError, match="content hash"):
        optimizer.step(first["experiment_id"])


def test_delay_and_cost_stresses_change_eligibility(repository):
    spec = Experiment.model_validate(normalized(Experiment.model_validate(payload(repository))))
    optimizer = Optimizer(repository)
    _, quotes = optimizer.load_quotes(spec)
    times = [quote.ts for quote in quotes]
    row = next(row for row in candidates(spec)[0] if row.get("key"))
    bounds = chronological_windows(spec)[0][0]["train"]
    task = {"strategy": row["strategy"], "bounds": bounds}
    base = evaluate(spec, quotes, times, task)
    delayed = evaluate(spec, quotes, times, {**task, "stress": {"name": "delay", "delay": 1}})
    slipped = evaluate(spec, quotes, times, {**task, "stress": {"name": "extra", "extra_slippage_usd": "0.02"}})
    assert base["metrics"]["expectancy"] == "0.5"
    assert delayed["ledger_sha256"] != base["ledger_sha256"]
    assert Decimal(slipped["metrics"]["expectancy"]) < Decimal(base["metrics"]["expectancy"])


def test_closure_reset_and_causal_regime_boundaries():
    spec = Strategy.model_validate({**STRATEGY, "indicators": [
        {"id": "slow", "kind": "sma", "timeframe": "5m", "period": 2}]})
    friday = parse_timestamp("2024-03-22T20:00:00Z")
    monday = parse_timestamp("2024-03-25T08:00:00Z")
    tape = [Quote(base + index * MINUTE, 0, Decimal(100 + index), Decimal(100 + index))
            for base in (friday, monday) for index in range(26)]
    signals = Signals(spec)
    anytime = {}
    for quote in tape:
        decision = signals.push(quote, 0)
        if decision:
            anytime[quote.ts] = decision[1].get(("slow", "value"))
    assert anytime[friday + 10 * MINUTE] == Decimal("106.5")
    assert anytime[monday + MINUTE] is None
    assert anytime[monday + 10 * MINUTE] == Decimal("106.5")
    regimes = classify_regimes(tape)
    assert (tape[26].key, "warmup") in regimes
    assert classify_regimes(tape[:-1]) == [entry for entry in regimes if entry[0] < tape[-1].key]
    assert session_open("overlap", parse_timestamp("2024-03-25T13:30:00Z"))
    assert not session_open("overlap", parse_timestamp("2024-04-02T15:30:00Z"))


def test_private_optimizer_routes(client, repository):
    plan = payload(repository)
    assert client.post("/optimization/start", json=plan, headers={"Authorization": ""}).status_code == 401
    assert client.get("/optimization/history", headers={"Authorization": ""}).status_code == 401
    response = client.post("/optimization/start", json=plan)
    assert response.status_code == 200, response.text
    identity = {"experiment_id": response.json()["experiment_id"]}
    assert client.post("/optimization/holdout", json=identity).status_code == 400
    assert client.post("/optimization/step", json=identity).json()["completed_jobs"] == 8
    assert client.post("/optimization/pause", json=identity).json()["status"] == "paused"
    assert client.get("/optimization/" + identity["experiment_id"]).json()["status"] == "paused"
    assert client.get("/optimization/history").json() == [{**identity, "status": "paused", "completed_jobs": 8}]


def test_isolated_optimum_reports_fragile_neighbors(repository):
    from core.optimization.ranking import build_selection, selection_jobs

    plan = Experiment.model_validate(normalized(Experiment.model_validate(payload(repository))))
    trials, _ = candidates(plan)
    folds, _ = chronological_windows(plan)
    jobs = selection_jobs(plan, trials, folds)
    selected = trials[0]["key"]
    result = lambda expectancy: {
        "liquidated": False, "metrics": {"closed_trades": 6, "expectancy": expectancy,
                                           "profit_factor": "2", "max_drawdown_fraction": "0.01"},
    }
    values = [(job, result("1" if job["candidate"] == selected else "-0.1")) for job in jobs]
    selection = build_selection(plan, trials, folds, values)
    assert selection["finalist"] == selected
    assert selection["isolated_optimum"] is True
    assert selection["neighbor_count"] == 1 and selection["resilient_neighbors"] == 0


def test_insufficient_trades_preserved_and_holdout_stays_sealed(repository):
    supplied = payload(repository)
    supplied["score"]["min_trades"] = 10
    optimizer = Optimizer(repository)
    result = finish(optimizer, optimizer.start(Experiment.model_validate(supplied)))
    assert result["result"]["selection"]["finalist"] is None
    assert len(result["result"]["history"]) == 12
    assert any("train:insufficient_closed_trades" in row["folds"][0]["rejections"]
               for row in result["result"]["selection"]["comparison"])
    with pytest.raises(ValueError, match="No eligible finalist"):
        optimizer.reveal(result["experiment_id"])


def test_fixed_finalist_never_evaluated_on_a_past_fold_test(repository):
    from core.optimization.ranking import diagnostics_jobs

    plan = Experiment.model_validate(normalized(Experiment.model_validate(payload(repository))))
    trials, _ = candidates(plan)
    folds, _ = chronological_windows(plan)
    selection = {"fold_winners": [trials[0]["key"], trials[0]["key"]], "finalist": trials[1]["key"]}
    fixed = [job for job in diagnostics_jobs(plan, trials, folds, selection)
             if job["phase"] == "test_finalist"]
    assert len(fixed) == 1
    assert fixed[0]["fold"] == 1 and fixed[0]["bounds"] == folds[1]["test"]
