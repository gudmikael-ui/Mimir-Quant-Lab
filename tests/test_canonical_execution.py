import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd
import pytest
from pydantic import ValidationError

from core.backtesting.engine import BacktestConfig, BacktestEngine
from core.data.quote_store import QuoteStore, connect_quotes
from core.engine.simulation_engine import SimulationEngine
from core.execution.engine import run_execution
from core.execution.models import ExecutionRequest
from core.execution.tape import ExecutionError

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "execution_golden.json").read_text())


def ticks(*prices):
    base = datetime(2024, 3, 25, 8, tzinfo=timezone.utc)
    return [[(base + timedelta(seconds=index)).isoformat(), str(bid), str(ask)]
            for index, (bid, ask) in enumerate(prices)]


def profile(**settings):
    return {"name": "Synthetic fixture profile", "contract_size": "1", "min_lots": "0.25",
            "lot_step": "0.25", "leverage": "10", "maintenance_margin_rate": "0.02", **settings}


def action(quotes, at, order_id, **settings):
    return {"action": "submit", "at": quotes[at][0], "order_id": order_id,
            "side": "buy", "order_type": "market", "lots": "1", **settings}


def cancel(quotes, at, order_id):
    return {"action": "cancel", "at": quotes[at][0], "order_id": order_id}


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMIR_MARKET_DATA_DIR", str(tmp_path / "library"))
    monkeypatch.setenv("VIBE_TRADE_CONFIG_DIR", str(tmp_path / "config"))
    return QuoteStore(tmp_path / "library"), tmp_path


def request_for(library, quotes, actions, *, balance="100", broker=None, venue="Fixture"):
    store, directory = library
    path = directory / "synthetic.csv"
    with path.open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["timestamp", "bid", "ask", "sequence"])
        writer.writerows([*row, "0"] if len(row) == 3 else row for row in quotes)
    feed = store.import_csv(path, instrument="XAUUSD", source="Synthetic", venue=venue, precision=3,
                            source_ref="fixture", synthetic=True)
    return {"dataset_id": feed["id"], "snapshot_sha256": feed["dataset_sha256"], "start": quotes[0][0],
            "end": quotes[-1][0], "profile": profile() if broker is None else broker,
            "initial_balance": balance, "actions": actions}


def execute(library, quotes, actions, **kwargs):
    return run_execution(library[0], ExecutionRequest.model_validate(request_for(library, quotes, actions, **kwargs)))


def fills(result):
    return [record for record in result["ledger"] if record["kind"] in {"entry", "exit"}]


def test_hand_calculated_partial_long_commissions_financing_and_margin(library):
    expected = GOLDEN["partial_long"]
    q = expected["quotes"]
    broker = profile(slippage_usd="0.1", commission_bps="10", commission_per_fill="0.1",
                     max_fill_lots_per_quote="0.5", long_financing_bps="100")
    result = execute(library, q, [
        action(q, 0, "long"),
        action(q, 2, "part", side="sell", lots="0.25", reduce_position="long"),
        action(q, 3, "rest", side="sell", lots="0.75", reduce_position="long"),
    ], broker=broker)
    actual = fills(result)
    assert len(actual) == len(expected["fills"])
    for observed, golden in zip(actual, expected["fills"]):
        assert {key: observed[key] for key in golden} == golden
    assert {key: result["final"][key] for key in expected["final"]} == expected["final"]
    assert result["final"]["positions"] == []
    assert result["synthetic"] is True
    assert result == run_execution(library[0], ExecutionRequest.model_validate(result["manifest"]))


def test_hand_calculated_short_gap_stop_and_fees(library):
    q = ticks((2000, 2001), (1990, 1991), (2030, 2031))
    result = execute(library, q, [
        action(q, 0, "short", side="sell", order_type="stop", price="1999", lots="0.1",
               stop_loss="2020", take_profit="1980"),
    ], balance="50", broker=profile(min_lots="0.1", lot_step="0.1", leverage="20",
                                   slippage_usd="0.25", commission_bps="10", commission_per_fill="0.05"))
    entry, exit_ = fills(result)
    assert entry["price_usd"] == "1989.75"
    assert exit_["price_usd"] == "2031.25"
    assert exit_["reason"] == "stop_loss"
    assert result["final"]["gross_realized_pnl"] == "-4.15"
    assert result["final"]["commission_total"] == "0.5"
    assert result["final"]["balance"] == "45.35"


def test_price_improvement_and_take_profit_limit_guard(library):
    q = ticks((100, 101), (94, 95), ("105.05", 106))
    result = execute(library, q, [
        action(q, 0, "limit", order_type="limit", price="100", stop_loss="90", take_profit="105"),
    ], broker=profile(slippage_usd="0.25"))
    entry, exit_ = fills(result)
    assert entry["price_usd"] == "95.25"
    assert exit_["price_usd"] == "105"
    assert exit_["reason"] == "take_profit"
    assert result["final"]["balance"] == "109.75"


def test_cancellations_are_effective_next_event_and_release_reserves(library):
    q = ticks((99, 100), (98, 99), (89, 90), (88, 89))
    result = execute(library, q, [
        action(q, 0, "pending", order_type="limit", price="90"),
        cancel(q, 1, "pending"),
        action(q, 3, "last"),
        cancel(q, 3, "last"),
    ])
    assert fills(result) == []
    assert [row["kind"] for row in result["ledger"]] == ["submit", "cancel_requested", "cancel", "submit", "cancel_requested"]
    assert result["ledger"][0]["reserved_margin"] == "10"
    assert result["ledger"][2]["reserved_margin"] == "0"
    assert result["final"]["queued_cancellations"] == ["last"]
    assert result["final"]["orders"][-1]["status"] == "pending"


def test_stop_latches_when_first_order_consumes_the_quote_capacity(library):
    q = ticks((99, 100), (101, 102), (99, 100))
    result = execute(library, q, [
        action(q, 0, "first"),
        action(q, 0, "stop", order_type="stop", price="102"),
    ], broker=profile(max_fill_lots_per_quote="1"))
    assert [(row["order_id"], row["price_usd"]) for row in fills(result)] == [("first", "102"), ("stop", "100")]
    assert [row["order_id"] for row in result["ledger"] if row["kind"] == "trigger"] == ["stop"]


def test_liquidation_preempts_protection_cancels_reserves_and_keeps_deficit(library):
    q = ticks((100, 101), (100, 101), (70, 71))
    result = execute(library, q, [
        action(q, 0, "long", stop_loss="90"),
        action(q, 1, "pending", lots="0.25", order_type="limit", price="50"),
        action(q, 2, "late"),
    ], broker=profile(leverage="20"), balance="10")
    entry, exit_ = fills(result)
    assert entry["price_usd"] == "101"
    assert exit_["reason"] == "liquidation" and exit_["price_usd"] == "70"
    assert result["final"]["balance"] == "-21"
    assert result["final"]["reserved_margin"] == "0"
    assert result["final"]["liquidated"]
    assert result["final"]["orders"][1]["status"] == "cancelled"
    assert result["ledger"][-1]["reason"] == "liquidated_account"


@pytest.mark.parametrize("balance", ["10", "50", "100", "1000"])
@pytest.mark.parametrize("broker", ["fictional-micro-usd", "fictional-standard-usd"])
def test_small_account_affordability(library, balance, broker):
    q = ticks((2300, "2300.2"), (2301, "2301.2"))
    result = execute(library, q, [action(q, 0, "entry", lots="0.01")], balance=balance, broker=broker)
    affordable = broker == "fictional-micro-usd" or balance == "1000"
    assert bool(fills(result)) == affordable
    if affordable:
        expected_price = "2301.22" if broker == "fictional-micro-usd" else "2301.2"
        assert fills(result)[0]["price_usd"] == expected_price
        assert Decimal(result["final"]["free_margin"]) >= 0
    else:
        assert result["ledger"][0]["reason"] == "insufficient_initial_margin"
        assert result["final"]["balance"] == balance


def test_fill_rechecks_margin_when_next_quote_gaps(library):
    q = ticks((99, 100), (999, 1000))
    result = execute(library, q, [action(q, 0, "entry")], balance="20")
    assert result["ledger"][0]["reserved_margin"] == "10"
    assert fills(result) == []
    assert result["ledger"][-1]["reason"] == "insufficient_fill_margin"


def test_static_account_conversion_and_close_quantity_cap(library):
    q = ticks((99, 100), (100, 101), (111, 112))
    result = execute(library, q, [
        action(q, 0, "long"),
        action(q, 1, "close", side="sell", lots="2", reduce_position="long"),
    ], broker=profile(account_currency="EUR", account_per_usd="0.9"))
    assert result["final"]["gross_realized_pnl"] == "9"
    assert result["final"]["balance"] == "109"
    assert result["final"]["positions"] == []
    assert result["final"]["orders"][-1]["status"] == "cancelled"
    assert result["final"]["orders"][-1]["remaining_lots"] == "1"


def test_future_mutation_preserves_earlier_ledger_and_prefix_result(library):
    a = ticks((99, 100), (100, 101), (105, 106), (110, 111))
    b = [*a[:3], [a[-1][0], "190", "191"]]
    moves = [action(a, 0, "long"), action(a, 2, "close", side="sell", reduce_position="long")]
    first = execute(library, a, moves, venue="Tape A")
    second = execute(library, b, moves, venue="Tape B")
    prefix = execute(library, a[:3], moves, venue="Prefix")
    cutoff = prefix["ledger"][-1]["ts_us"]
    assert first["manifest"]["snapshot_sha256"] != second["manifest"]["snapshot_sha256"]
    assert first["settings_sha256"] != second["settings_sha256"]
    assert first["ledger"] != second["ledger"]
    for result in (first, second):
        assert [row for row in result["ledger"] if row["ts_us"] <= cutoff] == prefix["ledger"]
    assert prefix["final"]["orders"][-1]["status"] == "pending"


def test_sequence_orders_same_timestamp_without_look_ahead(library):
    q = ticks((99, 100), (103, 104), (110, 111))
    q.insert(1, [q[0][0], "100", "101", "1"])
    result = execute(library, q, [action(q, 0, "long")])
    assert fills(result)[0]["sequence"] == 1
    assert fills(result)[0]["price_usd"] == "101"


def test_unsuitable_data_and_requests_are_rejected(library):
    q = ticks((99, 100), (103, 104), (110, 111))
    with pytest.raises(ExecutionError, match="observed quote event"):
        execute(library, q, [action(q, 0, "missing", sequence=7)])
    with pytest.raises(ExecutionError, match="lot_step"):
        execute(library, q, [action(q, 0, "unaligned", lots="0.1")])
    with pytest.raises(ExecutionError, match="unique"):
        execute(library, q, [action(q, 0, "repeat"), action(q, 1, "repeat")])
    with pytest.raises(ExecutionError, match="precision"):
        execute(library, q, [], balance="10.001")
    payload = request_for(library, q, [])
    with pytest.raises(ValidationError):
        ExecutionRequest.model_validate({**payload, "bars": []})
    with pytest.raises(ValidationError):
        ExecutionRequest.model_validate({**payload, "initial_balance": 10.01})
    with pytest.raises(ValidationError):
        ExecutionRequest.model_validate({**payload, "engine_version": "arbitrary"})
    with pytest.raises(ExecutionError, match="observed quote timestamps"):
        run_execution(library[0], ExecutionRequest.model_validate({**payload, "end": "2024-03-25T08:00:03Z"}))
    gap = [q[0], ["2024-03-25T08:10:00Z", "103", "104"]]
    with pytest.raises(ExecutionError, match="maximum quote gap"):
        execute(library, gap, [], venue="Gapped")


def test_snapshot_hash_is_verified_before_returning_ledger(library, tmp_path):
    q = ticks((99, 100), (103, 104))
    payload = request_for(library, q, [])
    path = library[0].snapshot_path(payload["dataset_id"], payload["snapshot_sha256"])
    copy = tmp_path / "changed.parquet"
    with connect_quotes(tmp_path / "db-temp") as db:
        db.execute("CREATE TABLE changed AS SELECT ts_us, seq, bid + 1 AS bid, ask FROM read_parquet(?)", [str(path)])
        db.table("changed").write_parquet(str(copy))
    copy.replace(path)
    with pytest.raises(ExecutionError, match="pinned content hash"):
        run_execution(library[0], ExecutionRequest.model_validate(payload))


def test_comparison_with_both_existing_python_engines(library):
    sample = GOLDEN["comparison"]
    q = sample["quotes"]
    result = execute(library, q, [action(q, 0, "long"), action(q, 1, "close", side="sell", reduce_position="long")],
                     balance=str(sample["initial"]), broker=profile(slippage_usd="0.1",
                                                                    commission_bps="10", commission_per_fill="0.1"))
    assert result["final"]["balance"] == sample["canonical_balance"]
    frame = pd.DataFrame([{"time": ts, "open": float(bid), "high": float(bid), "low": float(bid),
                           "close": float(bid), "volume": 0} for ts, bid, _ in q])
    backtest = BacktestEngine(frame, sample["initial"]).run(BacktestConfig(
        lambda i, *_: "long" if i == 0 else None, lambda i, *_: i == 2,
    ))
    simulation = SimulationEngine(frame, sample["initial"]).run(
        lambda i, *_: [{"action": "buy"}] if i == 0 else [{"action": "close"}] if i == 2 else [],
    )
    assert backtest.metrics.total_pnl == sample["legacy_python_pnl"]
    assert simulation.total_pnl == sample["legacy_python_pnl"]


def test_private_api_and_cli_return_same_hashed_manifest(client, library, tmp_path):
    q = ticks((99, 100), (103, 104))
    payload = request_for(library, q, [action(q, 0, "long")])
    assert client.get("/execution/profiles", headers={"Authorization": ""}).status_code == 401
    assert client.post("/execution/run", json=payload, headers={"Authorization": ""}).status_code == 401
    assert client.get("/execution/profiles").json()["profiles"]["fictional-micro-usd"]["contract_size"] == "1"
    response = client.post("/execution/run", json=payload)
    assert response.status_code == 200, response.text
    json_file = tmp_path / "run.json"
    json_file.write_text(json.dumps(payload))
    cli = subprocess.run([sys.executable, "-m", "vibe_trade", "execution", "run", str(json_file)],
                         capture_output=True, text=True, check=True)
    assert json.loads(cli.stdout) == response.json()
    unknown = client.post("/execution/run", json={**payload, "snapshot_sha256": "0" * 64})
    assert unknown.status_code == 400


def test_reserve_cannot_be_reused_and_cancellation_cannot_retroactively_unfill(library):
    q = ticks((99, 100), (100, 101), (100, 101))
    result = execute(library, q, [
        action(q, 0, "first"),
        action(q, 0, "second"),
        cancel(q, 1, "first"),
    ], balance="15")
    assert [row["order_id"] for row in fills(result)] == ["first"]
    assert result["ledger"][1]["reason"] == "insufficient_initial_margin"
    assert result["ledger"][-1]["kind"] == "cancel_ignored"
    assert result["final"]["reserved_margin"] == "0"


def test_partial_stop_stays_latched_even_in_take_profit_range(library):
    q = ticks((99, 100), (100, 101), (101, 102), (90, 91), (120, 121))
    result = execute(library, q, [action(q, 0, "long", stop_loss="95", take_profit="110")],
                     broker=profile(max_fill_lots_per_quote="0.5"))
    exits = [row for row in fills(result) if row["kind"] == "exit"]
    assert [(row["lots"], row["price_usd"], row["reason"]) for row in exits] == [
        ("0.5", "90", "stop_loss"), ("0.5", "120", "stop_loss"),
    ]
    assert result["final"]["balance"] == "103.5"


def test_non_usd_conversion_must_be_explicit():
    from core.execution.models import BrokerProfile

    with pytest.raises(ValidationError, match="explicit account_per_usd"):
        BrokerProfile.model_validate(profile(account_currency="EUR"))


def test_higher_initial_margin_rate_overrides_leverage(library):
    q = ticks((99, 100), (100, 101))
    result = execute(library, q, [action(q, 0, "entry")], balance="25",
                     broker=profile(leverage="20", initial_margin_rate="0.3"))
    assert result["ledger"][0]["reason"] == "insufficient_initial_margin"
    assert result["final"]["balance"] == "25"
