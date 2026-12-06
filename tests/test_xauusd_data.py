from pathlib import Path
from hashlib import sha256
import subprocess
import sys

import pytest

from core.data import fetcher
from core.data.instruments import XAUUSD
from core.data.quote_import import QuoteDataError, parse_timestamp
from core.data.quote_query import TIMEFRAMES, query_bars, session_windows
from core.data.quote_store import QuoteStore

FIXTURES = Path(__file__).parent / "fixtures"
CANONICAL = FIXTURES / "xauusd_synthetic.csv"
METADATA = dict(instrument="XAU/USD", source="Fixture", venue="Synthetic lab", precision=3,
                source_ref="tests/fixtures/xauusd_synthetic.csv", synthetic=True)


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("MIMIR_MARKET_DATA_DIR", str(tmp_path / "library"))
    return QuoteStore(tmp_path / "library")


@pytest.fixture
def imported(library):
    return library.import_csv(CANONICAL, **METADATA)


@pytest.mark.parametrize("symbol", ["XAUUSD", "XAU/USD", "XAU-USD", "xau usd", "gold", "spot gold"])
def test_identity_is_offline_across_resolution_paths(library, monkeypatch, symbol):
    monkeypatch.setattr(fetcher, "_parse_query_llm", lambda _: pytest.fail("Gold must resolve without a model"))
    monkeypatch.setattr(fetcher, "_fetch_yfinance", lambda *args: pytest.fail("No futures substitution"))
    monkeypatch.setattr(fetcher, "_fetch_ccxt", lambda *args: pytest.fail("No crypto substitution"))
    assert fetcher.resolve_symbol(symbol) == XAUUSD
    assert fetcher.parse_query(f"load {symbol} 1H")["symbol"] == XAUUSD
    assert fetcher.detect_provider(symbol) == "offline"
    with pytest.raises(QuoteDataError, match="No XAUUSD"):
        fetcher.fetch(symbol)
    with pytest.raises(QuoteDataError, match="separate futures"):
        fetcher.fetch(symbol, source="yfinance")


def test_explicit_gold_futures_stays_a_distinct_feed(monkeypatch):
    monkeypatch.setattr(fetcher, "_fetch_yfinance", lambda symbol, *_: symbol)
    assert fetcher.fetch("gold futures") == "GC=F"
    assert fetcher.parse_query("load gold futures 1H")["symbol"] == "GC=F"
    assert fetcher.parse_query("fetch gold, not GC=F")["symbol"] == "XAUUSD"
    assert fetcher.parse_query("fetch gold spot rather than gold futures")["symbol"] == "XAUUSD"
    monkeypatch.setattr(fetcher, "_parse_query_llm", lambda _: {"symbol": "GC=F"})
    assert fetcher.parse_query("load btc 1h")["symbol"] == "BTC"


def test_import_identity_bytes_hash_and_reordering(library, imported, tmp_path):
    assert imported["instrument"] == XAUUSD
    assert imported["quote_count"] == 6
    assert imported["duplicates"] == 1
    assert imported["input_sha256"] == sha256(CANONICAL.read_bytes()).hexdigest()
    lines = CANONICAL.read_text().splitlines()
    reversed_file = tmp_path / "reverse.csv"
    reversed_file.write_text("\n".join([lines[0], *reversed(lines[1:])]) + "\n")
    second = library.import_csv(reversed_file, **METADATA)
    assert second["dataset_sha256"] == imported["dataset_sha256"]
    assert second["input_sha256"] != imported["input_sha256"]
    assert second["added"] == 0
    assert second["duplicates"] == 7
    assert len(library.history(imported["id"])) == 2
    assert library.snapshot_path(imported["id"], second["dataset_sha256"]).is_file()
    with pytest.raises(QuoteDataError, match="separate futures"):
        library.import_csv(CANONICAL, **{**METADATA, "instrument": "GC=F"})
    with pytest.raises(QuoteDataError, match="No XAUUSD"):
        fetcher.fetch("XAUUSD")  # Synthetic feeds require explicit selection.


@pytest.mark.parametrize("line,error", [
    ("2024-03-25T08:00:00Z,2300.1,2300.0", "Ask is below bid"),
    ("2024-03-25T08:00:00,2300.0,2300.1", "explicit timezone"),
    ("2024-03-25T08:00:00.0000001Z,2300.0,2300.1", "fractional"),
    ("2024-03-25T08:00:00Z,2300.0001,2300.1", "precision"),
    ("2024-03-25T08:00:00Z,NaN,2300.1", "positive decimal"),
    ("2024-03-25T08:00:00+00:99,2300.0,2300.1", "Invalid timestamp offset"),
])
def test_invalid_data_does_not_publish(library, tmp_path, line, error):
    file = tmp_path / "bad.csv"
    file.write_text("timestamp,bid,ask\n" + line + "\n")
    with pytest.raises(QuoteDataError, match=error):
        library.import_csv(file, **METADATA)
    assert not library.list_datasets()


def test_adapter_retains_subsecond_utc_and_bid_ask(library):
    feed = library.import_csv(FIXTURES / "dukascopy_style_synthetic.csv", **{
        **METADATA, "source": "Dukascopy", "input_format": "dukascopy-csv", "source_ref": "synthetic adapter fixture",
    })
    assert feed["start"] == "2024-03-25T08:00:00.125000Z"
    assert feed["end"] == "2024-03-25T08:00:01.567000Z"
    candle = query_bars(library, feed["id"], "1m")["bars"][0]
    assert candle["bid_scaled"]["close"] == 2_310_005
    assert candle["ask_scaled"]["open"] == 2_310_101


@pytest.mark.parametrize("frame", list(TIMEFRAMES))
def test_timeframe_exact_values_quality_and_bid_ask(library, imported, frame):
    result = query_bars(library, imported["id"], frame)
    candle = result["bars"][0]
    assert all(candle["bid_scaled"][kind] <= candle["ask_scaled"][kind] for kind in ("open", "high", "low", "close"))
    assert candle["time"] % (TIMEFRAMES[frame] * 60) == 0
    assert "volume" not in candle
    assert result["warnings"][-1].startswith("Synthetic")
    if frame == "1m":
        assert candle["bid_scaled"] == {"open": 2310001, "high": 2310012, "low": 2309911, "close": 2309911}
        assert candle["quote_count"] == 3
        assert candle["complete"]
        assert result["quality"]["interbar_gap_minutes"] == 2
        assert not result["bars"][-1]["complete"]
    if frame == "5m":
        assert candle["missing_minutes"] == 2
        assert not candle["complete"]
        assert candle["bid_scaled"]["close"] == 2312101
        assert candle["ask_scaled"]["close"] == 2312201


def test_incremental_future_data_does_not_change_earlier_candles(library, imported, tmp_path):
    dataset = imported["id"]
    cutoff = "2024-03-25T08:06:00Z"
    early = query_bars(library, dataset, "1m", as_of=cutoff)
    file = tmp_path / "update.csv"
    file.write_text("timestamp,bid,ask\n2024-03-25T08:05:00Z,2312.250,2312.350\n"
                    "2024-03-25T08:06:00Z,2400.0,2400.1\n")
    update = library.import_csv(file, **METADATA)
    assert update["dataset_sha256"] != imported["dataset_sha256"]
    assert update["added"] == update["duplicates"] == 1
    assert library.snapshot_path(dataset, imported["dataset_sha256"]).is_file()
    pinned = query_bars(library, dataset, "1m", as_of=cutoff, snapshot=imported["dataset_sha256"])
    assert pinned == early
    after = query_bars(library, dataset, "1m", as_of=cutoff)
    for field in ("bars", "quality", "warnings"):
        assert after[field] == early[field]
    file.write_text("timestamp,bid,ask\n2024-03-25T08:05:00Z,2400,2401\n")
    with pytest.raises(QuoteDataError, match="Conflicting quotes"):
        library.import_csv(file, **METADATA)
    assert library.get_dataset(dataset)["dataset_sha256"] == update["dataset_sha256"]


@pytest.mark.parametrize("session,date,hour", [
    ("london", "2024-03-25", "08"), ("london", "2024-04-01", "07"),
    ("london", "2024-10-28", "08"),
    ("new-york", "2024-03-04", "13"), ("new-york", "2024-03-11", "12"),
    ("new-york", "2024-11-04", "13"),
])
def test_sessions_use_market_local_dst(session, date, hour):
    start = parse_timestamp(f"{date}T00:00:00Z")
    end = parse_timestamp(f"{date}T23:59:59Z")
    (opens, closes), = session_windows(start, end, session).values()
    assert opens == parse_timestamp(f"{date}T{hour}:00:00Z")
    assert closes - opens == 9 * 3600 * 1_000_000


def test_session_filter_drops_quotes_outside_window(library, imported):
    dataset = imported["id"]
    assert len(query_bars(library, dataset, "4H", session="london")["bars"]) == 1
    assert query_bars(library, dataset, "4H", session="new-york")["bars"] == []


def test_private_api_and_chat_resolve_the_same_instrument(client, imported, monkeypatch):
    assert client.get("/market-data/datasets", headers={"Authorization": ""}).status_code == 401
    monkeypatch.setattr(fetcher, "_parse_query_llm", lambda *_: pytest.fail("Unexpected LLM"))
    listed = client.get("/market-data/datasets")
    assert listed.status_code == 200 and listed.json()[0]["id"] == imported["id"]
    bars = client.get(f"/market-data/datasets/{imported['id']}/bars", params={"timeframe": "5m"})
    assert bars.status_code == 200 and bars.json()["bars"][0]["ask_scaled"]["close"] == 2312201
    fetched = client.post("/fetch-data", json={"symbol": "XAU/USD", "interval": "1m"})
    assert fetched.status_code == 400 and "No XAUUSD" in fetched.json()["detail"]
    chat = client.post("/chat", json={"mode": "pattern", "message": "Load gold 1m"})
    assert chat.status_code == 200 and "No XAUUSD" in chat.json()["reply"]
    plan = client.post("/plan", json={"message": "Load XAU/USD 1m"})
    assert plan.status_code == 200 and plan.json()["steps"][0]["message"] == "Load XAU/USD 1m"


def test_cli_list_and_no_silent_fallback(imported, tmp_path, monkeypatch):
    monkeypatch.setenv("VIBE_TRADE_CONFIG_DIR", str(tmp_path / "config"))
    cli = [sys.executable, "-m", "vibe_trade"]
    result = subprocess.run([*cli, "market-data", "list"], capture_output=True, text=True, check=True)
    assert imported["id"] in result.stdout
    result = subprocess.run([*cli, "fetch", "XAU/USD", "1m"], capture_output=True, text=True)
    assert result.returncode == 1 and "No XAUUSD" in result.stdout


def test_concurrent_increments_keep_both_batches(library, imported, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    files = []
    for index in (6, 7):
        file = tmp_path / f"update-{index}.csv"
        file.write_text(f"timestamp,bid,ask\n2024-03-25T08:{index:02}:00Z,2310,2310.1\n")
        files.append(file)
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(lambda file: library.import_csv(file, **METADATA)["added"], files)) == 2
    assert library.get_dataset(imported["id"])["quote_count"] == 8
    assert len(library.history(imported["id"])) == 3
