import json
from decimal import Decimal, localcontext
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from core.data.quote_import import iso_utc
from core.data.quote_store import QuoteStore
from core.execution.engine import DAY_US, wire
from core.execution.models import BrokerProfile
from core.execution.tape import Quote
from core.governance.analytics import correlation, gate_results, net_returns, order_rows, scores
from core.governance.portfolio import joint_fold
from core.governance.schema import Allocation, Evaluation, Gates, Registration, Scoring, Transition
from core.governance.store import Registry
from core.optimization.schema import Experiment
from core.optimization.store import Optimizer
from core.research.runner import digest
from core.research.schema import Strategy
from test_optimization import PROFILE, STRATEGY, finish, payload

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "governance_golden.json").read_text())
D = Decimal


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMIR_MARKET_DATA_DIR", str(tmp_path / "market"))
    return Registry(QuoteStore(tmp_path / "market"))


def development(registry, *, venue="first", name="cross", fail_block=None):
    config = payload(registry.store, venue=venue, fail_block=fail_block)
    config["research"]["strategy"] = {**STRATEGY, "name": name}
    optimizer = Optimizer(registry.store)
    run = finish(optimizer, optimizer.start(Experiment.model_validate(config)))
    winner = run["result"]["selection"]["fold_winners"][0]
    strategy = next(row["strategy"] for row in run["manifest"]["candidates"] if row.get("key") == winner)
    registered = registry.register(Registration.model_validate({"strategy": strategy, "note": "synthetic check"}))
    return run, registered


def move(registry, item, state, evidence=None):
    return registry.transition(Transition(strategy_id=item["strategy_id"],
                               expected_event=item["history"][-1]["event_id"], state=state,
                               reason="operator review", evidence=evidence))


def test_full_utc_return_geometric_and_negative_periods():
    with localcontext() as context:
        context.prec = 60
        marks = [{"ts_us": (i + 1) * DAY_US - 1, "equity": D(amount), "gross_exposure": D(0)}
                 for i, amount in enumerate(GOLDEN["equity"])]
        result = net_returns([([0, DAY_US * 3], marks, D(100))])
        assert wire(list(result["daily"].values())) == GOLDEN["daily"]
        assert wire(result["monthly"]["1970-01"]["net_return"]) == GOLDEN["aggregate"]
        assert result["geometric_daily"] == pytest.approx(D(".99") ** (D(1) / 3) - 1)
        assert result["negative_periods"] == {"weekly": 1, "monthly": 1, "annual": 1}
        flat_gap = net_returns([([0, DAY_US * 3], [marks[0], marks[2]], D(100))])
        assert flat_gap["daily"] == result["daily"]
        stale = net_returns([([0, DAY_US * 3], [{**marks[0], "gross_exposure": D(100)}, marks[2]], D(100))])
        assert stale["invalid_days"] == 1 and stale["geometric_daily"] is None


def test_correlation_aligns_dates_and_ignores_undefined():
    x = {"a": D(1), "b": D(0), "c": D(-1), "d": None}
    y = {"a": D(-1), "b": D(0), "c": D(1), "e": D(8)}
    assert correlation(x, y) == {"observations": 3, "pearson": D(-1)}
    assert correlation(x, {"a": D(1), "b": D(1), "c": D(1)})["pearson"] is None
    assert correlation(x, {"e": D(1)})["observations"] == 0


def test_score_profiles_and_nonoverrideable_gates():
    base = {"days": 30, "trades": 50, "drawdown": D(".1"), "depletion": D(".01"),
            "liquidation": D(".01"), "feasibility": D(".95"), "consistency": D(".8"),
            "cost_degradation": D(".1"), "missing_minutes": 0, "qualified": True, "complete": True,
            "geo": D(".002"), "adaptability": D(".5"), "valid_returns": True, "risk_horizon": 40, "no_realized_breach": True}
    conservative = scores(base, Scoring(profile="conservative"))
    assert conservative["components"]["capital_protection"]["weight_percent"] == 50
    assert scores(base, Scoring())["components"]["net_returns"]["contribution"] == 25
    assert scores(base, Scoring(profile="aggressive"))["components"]["net_returns"]["contribution"] == 45
    all_returns = Scoring(profile="custom", weights={"capital_protection": 0, "net_returns": 100,
                                    "consistency": 0, "market_adaptability": 0, "execution_feasibility": 0})
    failed = {**base, "drawdown": D(".8")}
    risk = gate_results(failed, Gates())
    assert [item["gate"] for item in risk if not item["passed"]] == ["drawdown"]
    good = {**base, "geo": D("0")}
    rows, front = order_rows([{"strategy_id": "too-risky", "eligible": False, "scores": scores(failed, all_returns)},
                              {"strategy_id": "eligible", "eligible": True, "scores": scores(good, all_returns)}])
    assert rows[0]["strategy_id"] == "eligible" and front == ["eligible"]


def test_joint_account_checks_margin_with_two_sleeves(monkeypatch):
    profile = BrokerProfile.model_validate({**PROFILE, "leverage": "20"})
    tape = [Quote(i * DAY_US, 0, D(99), D(100)) for i in range(3)]
    instruction = {"action": "submit", "at": iso_utc(0), "order_id": "entry-1", "order_type": "market",
                   "sequence": 0, "side": "buy", "lots": "1", "completed_candle_end_us": None}
    monkeypatch.setattr("core.governance.portfolio.evaluate_tape",
                        lambda *args, **kwargs: (None, SimpleNamespace(actions=[instruction], skips=[]), None))
    from core.research.schema import ResearchRequest

    request = ResearchRequest.model_construct(strategy=Strategy.model_validate({**STRATEGY, "risk": {**STRATEGY["risk"], "max_exposure_fraction": "100"}}))
    fold = SimpleNamespace(tape=tape, warmup=[], regimes=[])
    sleeves = [(name, fold, request, Allocation(strategy_id=name, capital_weight="0.5"))
               for name in ("a" * 64, "b" * 64)]
    _, shared = joint_fold(sleeves, profile, D(10))
    assert {key: shared[key] for key in GOLDEN["shared_margin"]} == GOLDEN["shared_margin"]
    _, funded = joint_fold(sleeves, profile, D(20))
    assert funded["entry_fills"] == 2
    assert funded["peak_active_sleeves"] == 2 and funded["overlap_quotes"] == 2
    assert funded["peak_gross"] == funded["peak_absolute_net"] == 200


def test_lifecycle_stale_ancestry_and_synthetic_nonpromotion(registry):
    run, item = development(registry)
    child = registry.register(Registration(strategy=Strategy.model_validate(item["strategy"]),
                              parents=[item["strategy_id"]], note="clone"))
    assert child["parents"] == [item["strategy_id"]]
    current = move(registry, item, "candidate")
    with pytest.raises(ValueError, match="stale"):
        move(registry, item, "candidate")
    current = move(registry, current, "under_research")
    specification = Evaluation.model_validate({
        "balance": "1000", "profile": PROFILE,
        "candidates": [{"strategy_id": item["strategy_id"], "experiment_id": run["experiment_id"]}],
    })
    review = registry.evaluate(specification)
    digest_value = review["evaluation_id"]
    assert digest({key: value for key, value in review.items() if key != "evaluation_id"}) == digest_value
    assert review["ranking"][0]["synthetic"] and not review["ranking"][0]["eligible"]
    with pytest.raises(ValueError, match="non-synthetic"):
        move(registry, current, "validated_for_paper_testing", digest_value)
    rejected = move(registry, current, "rejected", digest_value)
    assert rejected["history"][-1]["evidence"] == digest_value
    assert set(item["state"] for item in rejected["history"]) == {"discovered", "candidate", "under_research", "rejected"}


def test_rank_and_portfolio_ignore_holdout_and_test_price_future(registry):
    first, a = development(registry, name="cross-a")
    second, b = development(registry, name="cross-b")
    records = [{"strategy_id": entry["strategy_id"], "experiment_id": run["experiment_id"]}
               for run, entry in [(first, a), (second, b)]]
    request = Evaluation.model_validate({
        "balance": "1000", "profile": {**PROFILE, "min_lots": "0.25", "lot_step": "0.25"}, "candidates": records,
        "allocations": [{"strategy_id": item["strategy_id"], "capital_weight": "0.5"} for item in records],
        "policy": {"frozen_before": iso_utc(0), "routes": {}},
    })
    report = registry.evaluate(request)
    assert report["portfolio"]["independent_asset_count"] == 1
    assert report["portfolio"]["static"]["folds"][0]["entry_fills"] > 0
    assert report["portfolio"]["routing_diagnostic"]["folds"][0]["entry_fills"] == 0
    with sqlite3.connect(Optimizer(registry.store).path) as db:
        db.execute("UPDATE experiments SET holdout='intentionally invalid'")
    assert registry.evaluate(request.model_copy(update={"candidates": list(reversed(request.candidates))})) == report
    changed_run, changed = development(registry, name="cross-a", venue="future", fail_block=5)
    revised = registry.evaluate(Evaluation.model_validate({"balance": "1000",
        "profile": {**PROFILE, "min_lots": "0.25", "lot_step": "0.25"},
        "candidates": [{"strategy_id": changed["strategy_id"], "experiment_id": changed_run["experiment_id"]}]}))
    original = next(row for row in report["ranking"] if row["strategy_id"] == a["strategy_id"])
    assert revised["ranking"][0]["metrics"] == original["metrics"]
    assert revised["ranking"][0]["returns"] == original["returns"]


@pytest.mark.parametrize(("balance", "feasible"), [("10", False), ("50", False), ("100", False),
                                                    ("500", True), ("1000", True)])
def test_selected_balance_replays_lot_minimum_and_margin(registry, balance, feasible):
    # The margin for 40 underlying units is about 202 at leverage 20.
    profile = {**PROFILE, "contract_size": "100", "leverage": "20", "min_lots": "0.4", "lot_step": "0.4"}
    strategy = {**STRATEGY, "risk": {**STRATEGY["risk"], "amount": "150"}}
    config = payload(registry.store)
    config["research"]["strategy"] = strategy
    config["dimensions"] = [{"path": "risk.amount", "start": "149", "stop": "150", "step": "1"}]
    optimizer = Optimizer(registry.store)
    run = finish(optimizer, optimizer.start(Experiment.model_validate(config)))
    winner = run["result"]["selection"]["fold_winners"][0]
    picked = next(row["strategy"] for row in run["manifest"]["candidates"] if row.get("key") == winner)
    asset = registry.register(Registration.model_validate({"strategy": picked, "note": "wallet fixture"}))
    report = registry.evaluate(Evaluation.model_validate({"balance": balance, "profile": profile,
        "candidates": [{"strategy_id": asset["strategy_id"], "experiment_id": run["experiment_id"]}]}))
    assert bool(report["ranking"][0]["filled_entries"]) == feasible


def test_private_governance_api(client, registry):
    assert client.get("/governance/strategies", headers={"Authorization": ""}).status_code == 401
    assert client.get("/governance/profiles").json()["balanced"]["capital_protection"] == 35
    created = client.post("/governance/register", json={"strategy": STRATEGY, "note": "api check"})
    assert created.status_code == 200, created.text
    identity = created.json()["strategy_id"]
    assert client.get("/governance/strategies").json()[0]["strategy_id"] == identity


def test_pinned_monte_carlo_bounds_and_scenario_binding(monkeypatch):
    from core.governance.evidence import risk_bounds
    from core.governance.schema import Candidate
    from core.monte_carlo.schema import Scenario

    identity, pin = "a" * 64, "b" * 64
    candidate = Candidate(strategy_id="c" * 64, experiment_id=identity,
                          simulation_id="d" * 64, scenario="baseline")
    profile = BrokerProfile.model_validate(PROFILE)
    request = SimpleNamespace(initial_balance=D("1000"), profile=profile,
                              strategy=Strategy.model_validate(STRATEGY))
    scenario = wire(Scenario.model_validate({"name": "baseline", "sizing": "fixed", "risk": "1.1",
                                             "balance": "1000", "profile": PROFILE}).model_dump())
    state = {"status": "complete", "result_sha256": "f" * 64,
             "manifest": {"sample_size": 31,
                          "source": {"experiment_id": identity, "development_sha256": pin,
                                     "kind": "walk_forward_fold_tests"},
                          "spec": {"method": "bootstrap", "horizon": 40, "confidence": "0.95",
                                   "scenarios": [scenario]}},
             "result": {"scenarios": [{"name": "baseline", "depletion": {"wilson_interval": [0, .018]},
                                       "liquidation": {"wilson_interval": [0, .019]},
                                       "infeasible": {"wilson_interval": [0, .05]}}]}}
    monkeypatch.setattr("core.governance.evidence.MonteCarlo.get", lambda self, key: state)
    assert risk_bounds(SimpleNamespace(root=Path(".")), candidate, pin, request) == (
        D(".018"), D(".019"), D(".95"), 40, state["result_sha256"])
    state["manifest"]["spec"]["method"] = "permutation"
    assert risk_bounds(SimpleNamespace(root=Path(".")), candidate, pin, request)[-1] == "unmatched_monte_carlo_source"


def test_synthetic_qualification_is_rejected(registry):
    from core.governance.schema import Qualification

    spec = payload(registry.store)["research"]
    decision = Qualification(dataset_id=spec["dataset_id"], snapshot_sha256=spec["snapshot_sha256"],
                             rights_reference="training fixture", quality_reference="synthetic labels")
    with pytest.raises(ValueError, match="Synthetic snapshots"):
        registry.qualify(decision)
