import json
from pathlib import Path
import sqlite3

import numpy as np
import pytest

from core.data.quote_store import QuoteStore
from core.monte_carlo.engine import FIELDS, Observations, sample_indices, simulate
from core.monte_carlo.metrics import loss_tail, summarize
from core.monte_carlo.schema import Simulation
from core.monte_carlo.store import MonteCarlo
from core.optimization.schema import Experiment
from core.optimization.store import Optimizer
from core.research.runner import digest
from test_optimization import finish, payload

GOLD = json.loads((Path(__file__).parent / "fixtures" / "monte_carlo_golden.json").read_text())
PROFILE = {"name": "Fictional golden", "contract_size": "1", "min_lots": "1", "lot_step": "1", "leverage": "10"}
BASE = {"name": "single", "balance": "100", "sizing": "fixed", "risk": "10", "target": "120", "profile": PROFILE}


def plan(**override):
    return {"synthetic": {"label": "synthetic", "samples": GOLD["samples"]},
            "horizon": 2, "min_trades": 2, "seed": 31, "scenarios": [BASE], **override}


def matrix(spec):
    return simulate(spec, Observations.from_samples(spec.synthetic.samples), 0)


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMIR_MARKET_DATA_DIR", str(tmp_path / "market"))
    monkeypatch.setenv("VIBE_TRADE_CONFIG_DIR", str(tmp_path / "config"))
    return QuoteStore(tmp_path / "market")


def test_iid_analytical_weights_and_sampling_interval():
    spec = Simulation.model_validate(plan())
    values = matrix(spec)[0]
    terminal, count = np.unique(values[:, 0], return_counts=True)
    assert terminal.tolist() == GOLD["iid_terminal"]
    assert count / 1000 == pytest.approx([.25, .5, .25], abs=.04)
    result = summarize(spec.scenarios[0], spec, values)
    target = result["target"]
    assert target["probability"] == pytest.approx(GOLD["iid_target_probability"], abs=.04)
    assert target["wilson_interval"][0] < .25 < target["wilson_interval"][1]
    assert result["loss_tail"] == {"value_at_risk": 20.0, "expected_shortfall": 20.0}
    assert loss_tail(np.array([12, 8, 0, -2]), .625) == {
        "value_at_risk": 8.0, "expected_shortfall": pytest.approx((12 + 4) / 1.5)}


def test_permutation_is_sequence_risk_and_seed_reproduces():
    spec = Simulation.model_validate(plan(method="permutation", drawdowns=["0.095"]))
    values = matrix(spec)
    assert np.array_equal(values, matrix(spec))
    assert not np.array_equal(values, matrix(spec.model_copy(update={"seed": 8})))
    assert np.unique(values[0, :, 0]).tolist() == [100.0]
    result = summarize(spec.scenarios[0], spec, values[0])
    assert result["exceeds_drawdown"][0]["probability"] == pytest.approx(.5, abs=.05)
    assert sorted(np.unique(values[0, :, 1])) == pytest.approx([10 / 110, 0.1])
    assert result["completed_recovery_duration"]["min"] == 1
    assert result["terminal_underwater_duration_conditional"]["max"] == 1


def test_block_boundaries_regimes_and_dependence():
    samples = [{**GOLD["samples"][i % 2], "segment": "first" if i < 8 else "second",
                "regime": "quiet" if i < 8 else "active"} for i in range(16)]
    spec = Simulation.model_validate(plan(synthetic={"label": "synthetic", "samples": samples}))
    data = Observations.from_samples(spec.synthetic.samples)
    rng = np.random.default_rng(71)
    blocks = sample_indices("moving_block", data, 500, 9, 3, rng)
    assert np.all(np.diff(blocks[:, :3], axis=1) == 1)
    assert np.all((blocks[:, 0] < 8) == (blocks[:, 2] < 8))
    stationary = sample_indices("stationary", data, 1000, 20, 5, rng)
    expected_next = np.where(stationary[:, :-1] == 7, 0,
                             np.where(stationary[:, :-1] == 15, 8, stationary[:, :-1] + 1))
    assert np.mean(stationary[:, 1:] == expected_next) > .77
    regime = sample_indices("regime", data, 100, 20, 5, rng)
    assert np.all(data.labels[regime] == data.labels[np.arange(20) % len(samples)])
    iid = sample_indices("bootstrap", data, 1000, 20, 5, rng)
    assert np.mean(np.diff(iid, axis=1) == 1) < .1


def test_zero_risk_and_absorbing_depletion():
    scenarios = [{**BASE, "name": "zero", "risk": "0", "target": "100"},
                 {**BASE, "name": "loss", "depletion_floor": "80"}]
    samples = [GOLD["samples"][1]] * 2
    spec = Simulation.model_validate(plan(scenarios=scenarios, horizon=4,
                                          synthetic={"label": "synthetic", "samples": samples}))
    zero, losses = matrix(spec)
    assert np.all(zero[:, 0] == 100)
    assert np.all(zero[:, FIELDS.index("first_target")] == 0)
    assert np.all(zero[:, FIELDS.index("rejected")] == 0)
    assert np.all(losses[:, 0] == 80)
    assert np.all(losses[:, FIELDS.index("first_depletion")] == 2)
    assert np.all(losses[:, FIELDS.index("streak")] == 2)
    assert np.all(losses[:, FIELDS.index("underwater")] == 4)


def test_margin_liquidation_distinct_from_depletion_and_small_accounts():
    liquidation = {**BASE, "balance": "10", "profile": {**PROFILE, "leverage": "20", "maintenance_margin_rate": "0.05"}}
    adverse = [{**GOLD["samples"][0], "adverse_usd": "8"}] * 2
    spec = Simulation.model_validate(plan(scenarios=[liquidation], synthetic={"label": "synthetic", "samples": adverse}))
    values = matrix(spec)[0]
    assert np.all(values[:, 0] == 2)
    assert np.all(values[:, FIELDS.index("liquidated")] == 1)
    assert np.all(values[:, FIELDS.index("depleted")] == 0)
    balances = [10, 50, 100, 500, 1000]
    scenarios = [{**BASE, "name": f"wallet-{value}", "balance": str(value), "risk": "12",
                  "profile": "fictional-standard-usd"} for value in balances]
    rows = [{**sample, "entry_usd": "2300"} for sample in GOLD["samples"]]
    spec = Simulation.model_validate(plan(scenarios=scenarios, synthetic={"label": "synthetic", "samples": rows}))
    values = matrix(spec)
    assert np.all(values[:3, :, FIELDS.index("executed")] == 0)
    assert np.all(values[:3, :, FIELDS.index("rejected")] == 2)
    assert np.all(values[3:, :, FIELDS.index("executed")] == 2)
    assert summarize(spec.scenarios[0], spec, values[0])["feasibility"] == "rejected_no_feasible_execution"


def test_stress_and_compounding_share_scenarios():
    samples = [{**sample, "spread_usd": "1", "financing_usd": "0.25", "delay_delta_usd": ["-1"]}
               for sample in GOLD["samples"]]
    stress = {"spread": "2", "commission": "2", "financing": "2", "delay_events": 1,
              "extra_slippage_usd": "0.25", "expectancy_drag_r": "0.1", "loss_gap_usd": "2", "loss_cluster": "1"}
    stressed = {**BASE, "name": "combined", "balance": "1000", "risk": "30", "stress": stress}
    baseline = {**stressed, "name": "baseline", "stress": {}}
    specs = Simulation.model_validate(plan(synthetic={"label": "synthetic", "samples": samples}, scenarios=[baseline, stressed]))
    a, b = matrix(specs)
    assert np.mean(b[:, 0]) < np.mean(a[:, 0])
    spec = Simulation.model_validate(plan(scenarios=[
        {**BASE, "name": "static", "risk": "0.2", "sizing": "fractional", "compounding": False},
        {**BASE, "name": "dynamic", "risk": "0.2", "sizing": "fractional"}],
        synthetic={"label": "synthetic", "samples": [GOLD["samples"][0]] * 2}))
    assert matrix(spec)[:, 0, 0].tolist() == [140, 140]
    larger = spec.model_copy(update={"horizon": 4})
    assert matrix(larger)[:, 0, 0].tolist() == [180, 190]


def test_checkpoints_seeds_dedup_hashes_and_failed_samples(library):
    store = MonteCarlo(library)
    spec = Simulation.model_validate(plan(paths=6000))
    first = store.start(spec)
    key = first["simulation_id"]
    assert digest(first["manifest"]) == key
    assert store.start(spec) == first
    assert store.step(key)["completed_paths"] == 5000
    assert store.pause(key)["status"] == "paused"
    resumed = MonteCarlo(library).step(key)
    assert resumed["status"] == "complete"
    assert digest(resumed["result"]) == resumed["result_sha256"]
    assert store.step(key) == resumed
    failed = store.start(Simulation.model_validate(plan(min_trades=30)))
    assert failed["status"] == "failed" and "Insufficient sample" in failed["error"]
    assert store.step(failed["simulation_id"]) == failed


def test_corrupt_chunk_detected_before_final_results(library):
    store = MonteCarlo(library)
    key = store.start(Simulation.model_validate(plan(paths=6000)))["simulation_id"]
    store.step(key)
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE chunks SET values_blob=? WHERE offset=0", (b"altered",))
    with pytest.raises(ValueError, match="integrity"):
        store.step(key)
    assert store.get(key)["completed_paths"] == 5000


def test_oos_default_uses_development_data_and_never_reads_holdout(library):
    optimizer = Optimizer(library)
    development = finish(optimizer, optimizer.start(Experiment.model_validate(payload(library))))
    key = development["experiment_id"]
    store = MonteCarlo(library)
    spec = Simulation.model_validate(plan(experiment_id=key, synthetic=None))
    run = store.start(spec)
    assert run["manifest"]["source"]["kind"] == "walk_forward_fold_tests"
    assert run["manifest"]["source"]["development_sha256"] == development["result_sha256"]
    assert run["manifest"]["sample_size"] == 8
    optimizer.reveal(key)
    with sqlite3.connect(optimizer.path) as db:
        db.execute("UPDATE experiments SET holdout='invalid for optimizer export' WHERE id=?", (key,))
    assert store.start(spec) == run
    assert store.step(run["simulation_id"])["status"] == "complete"
    future = finish(optimizer, optimizer.start(Experiment.model_validate(
        payload(library, fail_block=5, venue="changed-future"))))
    future_run = store.start(spec.model_copy(update={"experiment_id": future["experiment_id"]}))
    assert future_run["manifest"]["sample_sha256"] == run["manifest"]["sample_sha256"]


def test_private_routes_and_scope(client, library):
    assert client.get("/monte-carlo/history", headers={"Authorization": ""}).status_code == 401
    assert client.post("/monte-carlo/start", json=plan(), headers={"Authorization": ""}).status_code == 401
    response = client.post("/monte-carlo/start", json=plan())
    assert response.status_code == 200, response.text
    key = response.json()["simulation_id"]
    assert client.post("/monte-carlo/step", json={"simulation_id": key}).json()["status"] == "complete"
    assert client.get("/monte-carlo/" + key).json()["result"]["scenarios"]
    assert client.get("/monte-carlo/history").json()[0]["simulation_id"] == key
