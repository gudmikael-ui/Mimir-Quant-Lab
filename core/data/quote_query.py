"""Point-in-time bid/ask candles, aligned to UTC with optional session filters."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from core.data.quote_import import EPOCH, QuoteDataError, epoch_us, iso_utc, parse_timestamp
from core.data.quote_store import QuoteStore, connect_quotes, market_data_root

MINUTE = 60_000_000
DAY = 1440 * MINUTE
TIMEFRAMES = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}
SESSIONS = {"london": "Europe/London", "new-york": "America/New_York"}
_KEYS = ("open", "high", "low", "close")


@lru_cache(maxsize=2)
def _timezone(name: str) -> ZoneInfo:
    # Use the lockfile's tzdata for repeatability across hosts.
    with files("tzdata.zoneinfo").joinpath(*name.split("/")).open("rb") as resource:
        return ZoneInfo.from_file(resource, key=name)


def normalize_timeframe(interval: str) -> str:
    key = interval.strip().lower()
    key = {"1min": "1m", "5min": "5m", "15min": "15m", "30min": "30m", "daily": "1d"}.get(key, key)
    if key not in TIMEFRAMES:
        raise QuoteDataError("Use 1m, 5m, 15m, 30m, 1H, 4H or 1D.")
    return key


def session_windows(start: int, end: int, session: str) -> dict[int, tuple[int, int]]:
    if session not in SESSIONS:
        raise QuoteDataError("Use all, london or new-york as the session.")
    zone = _timezone(SESSIONS[session])
    day = (EPOCH + timedelta(microseconds=start)).astimezone(zone).date()
    last_day = (EPOCH + timedelta(microseconds=end)).astimezone(zone).date()
    windows = {}
    while day <= last_day:
        if day.weekday() < 5:
            opens = epoch_us(datetime.combine(day, time(8), tzinfo=zone))
            closes = epoch_us(datetime.combine(day, time(17), tzinfo=zone))
            if closes > start and opens < end:
                windows[opens // DAY] = (opens, closes)
        day += timedelta(days=1)
    return windows


def _minutes_between(start: int, end: int, windows: dict[int, tuple[int, int]] | None) -> int:
    if end <= start:
        return 0
    if windows is None:
        return (end - start) // MINUTE
    covered = 0
    for day in range(start // DAY, (end - 1) // DAY + 1):
        if day in windows:
            opens, closes = windows[day]
            covered += max(0, min(end, closes) - max(start, opens))
    return covered // MINUTE


def query_bars(store: QuoteStore, dataset_id: str, interval: str, *, session: str = "all",
               since: str | None = None, as_of: str | None = None, limit: int = 2_000,
               snapshot: str | None = None) -> dict:
    timeframe = normalize_timeframe(interval)
    if session != "all" and session not in SESSIONS:
        raise QuoteDataError("Use all, london or new-york as the session.")
    if not 1 <= limit <= 50_000:
        raise QuoteDataError("Bar limit must be between 1 and 50000.")
    metadata = store.get_dataset(dataset_id, snapshot)
    first, last = parse_timestamp(metadata["start"]), parse_timestamp(metadata["end"])
    requested_start = parse_timestamp(since) if since else first
    requested_end = parse_timestamp(as_of) if as_of else last + 1
    if since and as_of and requested_start >= requested_end:
        raise QuoteDataError("since must be earlier than as_of.")
    start, end = max(first, requested_start), requested_end
    size = TIMEFRAMES[timeframe] * MINUTE
    windows = session_windows(start, end, session) if start < end and session != "all" else None

    rows = []
    if start < end and (windows is None or windows):
        parquet = store.snapshot_path(dataset_id, metadata["dataset_sha256"])
        if not parquet.is_file():
            raise QuoteDataError("The catalog snapshot is missing.")
        with TemporaryDirectory(prefix="mimir-query-") as directory, connect_quotes(Path(directory)) as quotes:
            if windows is not None:
                quotes.execute("CREATE TEMP TABLE hours (opens BIGINT, closes BIGINT)")
                quotes.executemany("INSERT INTO hours VALUES (?, ?)", list(windows.values()))
            filter_hours = "AND EXISTS (SELECT 1 FROM hours WHERE ts_us >= opens AND ts_us < closes)" if windows else ""
            rows = quotes.execute(f"""
                WITH eligible AS (
                    SELECT *, struct_pack(ts := ts_us, sequence := seq) AS ordering
                    FROM read_parquet(?) WHERE ts_us >= ? AND ts_us < ? {filter_hours}
                ), aggregated AS (
                    SELECT (ts_us // ?) * ? AS bucket,
                        arg_min(bid, ordering), max(bid), min(bid), arg_max(bid, ordering),
                        arg_min(ask, ordering), max(ask), min(ask), arg_max(ask, ordering),
                        count(*), count(DISTINCT ts_us // {MINUTE})
                    FROM eligible GROUP BY bucket
                )
                SELECT *, lag(bucket) OVER (ORDER BY bucket) AS previous
                FROM aggregated ORDER BY bucket DESC LIMIT ?
            """, [str(parquet), start, end, size, size, limit]).fetchall()

    scale = 10**metadata["precision"]
    bars = []
    for bucket, *values in reversed(rows):
        bid, ask = dict(zip(_KEYS, values[:4])), dict(zip(_KEYS, values[4:8]))
        count, observed, previous = values[8:]
        opens, closes = bucket, bucket + size
        if windows is not None:
            session_opens, session_closes = windows[bucket // DAY]
            opens, closes = max(opens, session_opens), min(closes, session_closes)
        missing = (closes - opens) // MINUTE - observed
        bars.append({
            "time": bucket // 1_000_000,
            **{key: value / scale for key, value in bid.items()},
            "bid_scaled": bid,
            "ask_scaled": ask,
            "quote_count": count,
            "missing_minutes": missing,
            "gap_before_minutes": _minutes_between(previous + size, bucket, windows) if previous is not None else 0,
            "complete": opens >= start and closes <= end and not missing,
        })
    quality = {
        "incomplete_bars": sum(not bar["complete"] for bar in bars),
        "missing_minutes": sum(bar["missing_minutes"] for bar in bars),
        "interbar_gap_minutes": sum(bar["gap_before_minutes"] for bar in bars),
    }
    warnings = []
    if not bars:
        warnings.append("No quotes match this timeframe and window.")
    if quality["incomplete_bars"]:
        warnings.append(f'{quality["incomplete_bars"]} candle(s) have missing minute coverage or a clipped boundary.')
    if quality["interbar_gap_minutes"]:
        warnings.append(f'{quality["interbar_gap_minutes"]} minute(s) between returned candles have no quotes.')
    if bars:
        warnings.append("Volume was not imported. Volume-based analysis lacks source data.")
    if metadata["synthetic"]:
        warnings.append("Synthetic fixture only. These are not historical market quotes.")
    return {"dataset": metadata, "timeframe": timeframe, "session": session, "bars": bars,
            "quality": quality, "warnings": warnings}


def offline_xauusd(interval: str, limit: int, source: str) -> dict:
    if source not in {"auto", "offline"}:
        raise QuoteDataError("XAUUSD spot/CFD uses an imported bid/ask dataset. GC=F is a separate futures symbol.")
    store = QuoteStore(market_data_root())
    datasets = [item for item in store.list_datasets() if not item["synthetic"]]
    if not datasets:
        raise QuoteDataError("No XAUUSD spot/CFD data is imported. Use vibe-trade market-data import or ask the workspace owner.")
    if len(datasets) > 1:
        raise QuoteDataError("Several XAUUSD feeds are imported. Select a source explicitly in Datasets or market-data bars.")
    result = query_bars(store, datasets[0]["id"], interval, limit=limit)
    if not result["bars"]:
        raise QuoteDataError("No imported quotes match this request.")
    metadata = result["dataset"]
    return {
        "symbol": metadata["instrument"], "source": metadata["source"], "interval": result["timeframe"],
        "bars": result["bars"], "metadata": {
            "rows": len(result["bars"]),
            "startDate": iso_utc(result["bars"][0]["time"] * 1_000_000),
            "endDate": iso_utc(result["bars"][-1]["time"] * 1_000_000),
            "symbol": metadata["instrument"], "nativeTimeframe": result["timeframe"],
            "quoteData": {**metadata, "timeframe": result["timeframe"], "session": result["session"],
                          "warnings": result["warnings"]},
        },
    }
