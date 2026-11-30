import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
import json
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError

from core.data.quote_import import parse_timestamp
from core.data.quote_store import QuoteStore
from core.execution.engine import run_execution, wire
from core.execution.models import ExecutionRequest
from core.execution.tape import Quote
from core.research.analytics import daily_statistics
from core.research.indicators import Candle, IndicatorState
from core.research.presets import PRESETS
from core.research.runner import digest, run_research
from core.research.schema import Condition, Indicator, ResearchRequest, Strategy
from core.research.signals import Signals, matches, session_open

D = Decimal
GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "research_golden.json").read_text())
BASE = datetime(2024, 3, 25, 8, tzinfo=timezone.utc)
PROFILE = {"name": "Synthetic golden", "contract_size": "1", "min_lots": "1", "lot_step": "1",
           "leverage": "10", "slippage_usd": "0.25", "commission_per_fill": "0.1"}
RISK = {"sizing": "fixed", "amount": "5.21", "stop": "fixed", "stop_distance": "2",
        "reward_to_risk": "2", "daily_loss_fraction": "0.1", "max_exposure_fraction": "3"}
STRATEGY = {"name": "golden", "decision_timeframe": "1m", "indicators": [],
            "entry": [{"left": "close", "op": "lt", "right": "101"}], "risk": RISK}


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMIR_MARKET_DATA_DIR", str(tmp_path / "market"))
    monkeypatch.setenv("VIBE_TRADE_CONFIG_DIR", str(tmp_path / "config"))
    return QuoteStore(tmp_path / "market"), tmp_path


def spec(library, quotes=GOLDEN["quotes"], *, strategy=STRATEGY, profile=PROFILE,
         balance="100", offset=None, venue="golden", start=BASE):
    store, directory = library
    offsets = offset if offset is not None else range(len(quotes))
    rows = [[(start + timedelta(minutes=minute)).isoformat(), *prices] for minute, prices in zip(offsets, quotes)]
    path = directory / "tape.csv"
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "bid", "ask"])
        writer.writerows(rows)
    feed = store.import_csv(path, instrument="XAUUSD", source="Synthetic", venue=venue, precision=3,
                            source_ref="offline", synthetic=True)
    return {"dataset_id": feed["id"], "snapshot_sha256": feed["dataset_sha256"], "start": rows[0][0],
            "end": rows[-1][0], "profile": profile, "initial_balance": balance, "strategy": strategy}


def run(library, **options):
    return run_research(library[0], ResearchRequest.model_validate(spec(library, **options)))


def test_independent_accounting_fixture_and_authoritative_ledger(library):
    result = run(library)
    assert result["data"]["synthetic"]
    assert [mark["equity"] for mark in result["equity"]] == GOLDEN["equity"]
    assert {key: result["metrics"][key] for key in GOLDEN["metrics"]} == GOLDEN["metrics"]
    fills = [[row[key] for key in ("kind", "lots", "price_usd", "commission")]
             for row in result["ledger"] if row["kind"] in {"entry", "exit"}]
    assert fills == GOLDEN["fills"]
    assert D(result["trades"][0]["r_multiple"]) == pytest.approx(D("1.0172744721689"))
    assert D(result["metrics"]["time_exposure_fraction"]) == pytest.approx(D(1) / 3)
    assert result["decisions"][0]["at"] == "2024-03-25T08:01:00Z"
    assert result["ledger"][1]["ts_us"] == parse_timestamp("2024-03-25T08:02:00Z")
    payload = {key: value for key, value in result["manifest"].items() if key not in {"strategy", "version"}}
    payload["actions"] = [{key: value for key, value in decision.items() if key != "completed_candle_end_us"}
                          for decision in result["decisions"]]
    canonical = run_execution(library[0], ExecutionRequest.model_validate(payload))
    assert canonical["ledger"] == result["ledger"]
    content_hash = result["result_sha256"]
    assert digest({key: value for key, value in result.items() if key != "result_sha256"}) == content_hash
    assert result == run_research(library[0], ResearchRequest.model_validate(result["manifest"]))


def test_future_mutations_preserve_prior_decisions_ledger_and_marks(library):
    original = run(library)
    changed = run(library, quotes=[*GOLDEN["quotes"][:-1], [90, 91]], venue="mutated")
    until = original["equity"][-2]["ts_us"]
    assert original["dataset_sha256"] != changed["dataset_sha256"]
    assert original["result_sha256"] != changed["result_sha256"]
    for field in ("ledger", "equity"):
        assert [row for row in original[field] if row["ts_us"] <= until] == [
            row for row in changed[field] if row["ts_us"] <= until
        ]
    assert original["decisions"][0] == changed["decisions"][0]
    assert original["metrics"]["net_pnl"] != changed["metrics"]["net_pnl"]


@pytest.mark.parametrize(("kind", "period", "series", "expected", "index"), [
    ("sma", 3, [1, 2, 3, 4], "3", 3),
    ("ema", 3, [1, 2, 3, 6], "4", 3),
    ("rsi", 2, [10, 12, 11], "66.6666666666666666667", 2),
    ("atr", 2, [10, 12, 11], "2.5", 2),
    ("adx", 2, [10, 12, 11, 13], "52.380952380952381", 3),
    ("high", 2, [10, 12, 20], "13", 2),
    ("low", 2, [10, 12, 1], "9", 2),
])
def test_indicator_reference_values(kind, period, series, expected, index):
    state = IndicatorState(Indicator(id="sample", kind=kind, timeframe="1m", period=period))
    output = [state.push(Candle(i * 60_000_000, D(value + 1), D(value - 1), D(value)))
              for i, value in enumerate(series)]
    assert not output[0]
    assert output[index]["value"] == pytest.approx(D(expected))


def test_macd_and_population_bollinger_references():
    macd = IndicatorState(Indicator(id="m", kind="macd", timeframe="1m", fast=2, slow=3, signal=2))
    band = IndicatorState(Indicator(id="b", kind="bollinger", timeframe="1m", period=2))
    candle = [Candle(i, D(n), D(n), D(n)) for i, n in enumerate([1, 2, 3, 4])]
    macd_values = [macd.push(row) for row in candle]
    assert macd_values[:2] == [{}, {}]
    assert macd_values[2] == {"value": D(".5")}
    assert macd_values[3] == {"value": D(".5"), "signal": D(".5"), "histogram": D(0)}
    assert band.push(candle[0]) == {}
    assert band.push(candle[1]) == {"value": D("1.5"), "lower": D(".5"), "upper": D("2.5")}


def test_completed_higher_timeframes_exclude_boundary_quote_and_reset_on_missing_minute():
    strategy = Strategy.model_validate({**STRATEGY, "indicators": [{"id": "slow", "kind": "sma",
                                                                   "period": 2, "timeframe": "5m"}]})
    base = parse_timestamp(BASE.isoformat())
    stream = Signals(strategy)
    values = {}
    for minute in [*range(13), 15, 16, *range(17, 26)]:
        price = D(100 + minute)
        outcome = stream.push(Quote(base + minute * 60_000_000, 0, price, price), 0)
        values[minute] = outcome[1].get(("slow", "value")) if outcome else None
    assert values[9] is None
    assert values[10] == D("106.5")  # mean of closes 104 and 109, excluding quote 110
    assert values[11] == D("106.5")
    assert values[15] is None and values[24] is None
    assert values[25] == D("121.5")
    assert (stream.missing_minutes, stream.gap_events) == (2, 1)


def test_london_range_and_dst_session_definitions():
    london = next(item for item in PRESETS if item.name == "london-opening-range")
    stream = Signals(london)
    base = parse_timestamp("2024-04-02T07:00:00Z")
    for minute in range(31):
        stamp = base + minute * 60_000_000
        outcome = stream.push(Quote(stamp, 0, D(100), D(100 + minute * 2)), 0)
        if outcome:
            assert outcome[1].get(("range", "value")) == (D(129) if minute == 30 else None)
    assert not session_open("london_after_open", base + 29 * 60_000_000)
    assert session_open("london_after_open", base + 30 * 60_000_000)
    assert session_open("new_york", parse_timestamp("2024-03-11T13:30:00Z"))
    assert not session_open("new_york", parse_timestamp("2024-03-08T13:30:00Z"))


@pytest.mark.parametrize("balance", ["10", "50", "100", "1000"])
def test_small_wallet_fictional_profile_minimum(library, balance):
    q = [[2300, 2301]] * 4
    strategy = {**STRATEGY, "entry": [{"left": "close", "op": "gte", "right": "close"}],
                "risk": {**RISK, "amount": "10", "max_exposure_fraction": "100"}}
    result = run(library, quotes=q, profile="fictional-standard-usd", balance=balance, strategy=strategy)
    assert bool(result["trades"]) == (balance == "1000")
    if balance != "1000":
        expected = "below_minimum_risk_or_exposure" if balance == "10" else "insufficient_margin_for_minimum"
        assert result["skips"][0]["reason"] == expected


def test_exposure_rechecked_at_gap_fill_and_daily_stop_schedules_next_quote(library):
    result = run(library, quotes=[*GOLDEN["quotes"][:2], [160, 161], [160, 161]])
    assert any(row.get("reason") == "exposure_limit" for row in result["ledger"])
    # With a wide stop, the daily loss gate (1%) triggers on the entry quote before the attached stop.
    strat = {**STRATEGY, "risk": {**RISK, "daily_loss_fraction": "0.01", "stop_distance": "10",
                                 "amount": "25"}}
    result = run(library, quotes=[[100, 101], [100, 101], [100, 101], [100, 101], [100, 101]],
                 strategy=strat, venue="daily")
    assert [row["kind"] for row in result["ledger"]] == ["submit", "entry", "submit", "exit"]
    assert result["ledger"][3]["ts_us"] > result["ledger"][1]["ts_us"]
    assert result["final"]["open_positions"] == 0
    assert [row["kind"] for row in result["risk_events"]] == ["daily_loss_limit"]


def test_metrics_daily_sampling_and_undefined_cases():
    day = 86_400_000_000
    marks = [{"ts_us": timestamp, "equity": D(value)} for timestamp, value in
             [(1, 100), (day - 1, 100), (2 * day - 1, 110), (3 * day - 1, 99), (3 * day, 110)]]
    with localcontext() as context:
        context.prec = 40
        returns, sharpe, sortino = daily_statistics(marks, 1)
    assert [row["return"] for row in returns] == [D("0.1"), D("-0.1")]
    assert sharpe == sortino == 0
    assert daily_statistics(marks[2:], 1)[1:] == (None, None)


def test_authenticated_api_cli_and_schema_reject_untrusted_extensions(client, library):
    payload = spec(library)
    assert client.get("/research/presets", headers={"Authorization": ""}).status_code == 401
    assert client.post("/research/run", json=payload, headers={"Authorization": ""}).status_code == 401
    assert len(client.get("/research/presets").json()["strategies"]) == 7
    attempt = {**payload, "strategy": {**STRATEGY, "python": "import os"}}
    assert client.post("/research/run", json=attempt).status_code == 422
    with pytest.raises(ValidationError):
        ResearchRequest.model_validate({**payload, "actions": [{"action": "submit"}]})
    result = client.post("/research/run", json=payload)
    assert result.status_code == 200, result.text
    path = library[1] / "spec.json"
    path.write_text(json.dumps(payload))
    archive = library[1] / "results"
    command = [sys.executable, "-m", "vibe_trade", "research", "run", str(path), "--archive", str(archive)]
    cli = subprocess.run(command, capture_output=True, text=True, check=True)
    assert json.loads(cli.stdout) == result.json()
    artifact = archive / f"mimir-research-{result.json()['result_sha256']}.json"
    assert json.loads(artifact.read_text()) == result.json()
    subprocess.run(command, capture_output=True, text=True, check=True)
    artifact.write_text("altered")
    repeat = subprocess.run(command, capture_output=True, text=True)
    assert repeat.returncode == 1 and "does not match" in repeat.stderr
    assert artifact.read_text() == "altered"


def test_short_structure_stop_and_fractional_risk(library):
    strategy = {
        **STRATEGY, "side": "sell",
        "indicators": [{"id": "swing", "kind": "high", "timeframe": "1m", "period": 2}],
        "risk": {**RISK, "sizing": "fractional", "amount": "0.0521", "stop": "structure",
                 "stop_indicator": "swing", "stop_distance": "1"},
    }
    result = run(library, quotes=[[100, 101]] * 5 + [[94, 95]], strategy=strategy)
    assert [skip["reason"] for skip in result["skips"][:2]] == ["stop_warmup", "stop_warmup"]
    entry = result["decisions"][0]
    assert (entry["lots"], entry["stop_loss"], entry["take_profit"]) == ("2", "101.5", "97")
    assert result["trades"][0]["gross_pnl"] == "9"
    assert result["trades"][0]["net_booked_pnl"] == "8.8"
    assert D(result["trades"][0]["planned_risk"]) <= D("5.21")


def test_signed_and_zero_condition_literals_and_missing_operands():
    cross = Condition.model_validate({"left": "close", "op": "cross_up", "right": "0"})
    negative = Condition.model_validate({"left": "close", "op": "lt", "right": "-1"})
    assert matches(cross, {"close": D(1)}, {"close": D(-1)})
    assert not matches(cross, {"close": D(1)}, {})
    assert matches(negative, {"close": D(-2)}, {})


def test_timed_benchmark_counts_only_completions_after_fill(library):
    preset = next(item for item in PRESETS if item.name == "long-5-bar-benchmark")
    result = run(library, quotes=[[100, 101]] * 9, strategy=wire(preset.model_dump()), balance="1000")
    assert result["decisions"][0]["at"] == "2024-03-25T08:01:00Z"
    assert result["decisions"][1]["at"] == "2024-03-25T08:07:00Z"
    exit_fill, = [row for row in result["ledger"] if row["kind"] == "exit"]
    assert exit_fill["ts_us"] == parse_timestamp("2024-03-25T08:08:00Z")
