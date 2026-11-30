"""Measure a synthetic offline workload without retaining any data."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from core.data.quote_query import query_bars
from core.data.quote_store import QuoteStore

START = datetime(2024, 1, 2, tzinfo=timezone.utc)


def write_quotes(path: Path, start: int, end: int):
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("timestamp", "bid", "ask"))
        for i in range(start, end):
            remainder = (i * 17) % 900
            writer.writerow(((START + timedelta(seconds=i)).isoformat(),
                             f"2300.{remainder:03}", f"2300.{remainder + 60:03}"))


def timed(function, *args, **kwargs):
    start = perf_counter()
    value = function(*args, **kwargs)
    return value, round(perf_counter() - start, 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=500_000)
    args = parser.parse_args()
    if args.rows < 1000:
        parser.error("--rows must be at least 1000")

    with TemporaryDirectory(prefix="mimir-quote-benchmark-") as directory:
        root = Path(directory)
        store = QuoteStore(root / "library")
        initial, update = root / "initial.csv", root / "update.csv"
        additional = args.rows // 10
        write_quotes(initial, 0, args.rows)
        write_quotes(update, args.rows - 1000, args.rows + additional)
        settings = dict(instrument="XAUUSD", source="Benchmark", venue="Synthetic benchmark",
                        precision=3, source_ref="scripts/benchmark_xauusd.py", synthetic=True)
        result, import_seconds = timed(store.import_csv, initial, **settings)
        new, update_seconds = timed(store.import_csv, update, **settings)
        assert new["added"] == additional and new["duplicates"] == 1000
        readings = {}
        for frame, session in (("1m", "all"), ("1h", "london"), ("1d", "all")):
            data, seconds = timed(query_bars, store, result["id"], frame, session=session, limit=50_000)
            readings[f"{frame}/{session}"] = {"seconds": seconds, "bars": len(data["bars"])}
        print(json.dumps({
            "initial_rows": args.rows, "incremental_rows": additional, "overlap": 1000,
            "import_seconds": import_seconds, "incremental_seconds": update_seconds,
            "raw_bytes": initial.stat().st_size,
            "initial_snapshot_bytes": store.snapshot_path(result["id"], result["dataset_sha256"]).stat().st_size,
            "latest_snapshot_bytes": store.snapshot_path(new["id"], new["dataset_sha256"]).stat().st_size,
            "catalog_bytes": (store.root / "catalog.sqlite3").stat().st_size,
            "query": readings,
        }, indent=2))


if __name__ == "__main__":
    main()
