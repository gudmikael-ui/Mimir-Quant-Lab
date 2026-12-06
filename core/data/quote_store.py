"""Immutable Parquet quote snapshots and a small, transactional SQLite catalog."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from struct import Struct
from tempfile import TemporaryDirectory

from core.data.instruments import XAUUSD, gold_symbol
from core.data.quote_import import QuoteDataError, iso_utc, normalize_csv

_SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (
    id TEXT PRIMARY KEY,
    instrument TEXT NOT NULL,
    source TEXT NOT NULL,
    venue TEXT NOT NULL,
    precision INTEGER NOT NULL,
    synthetic INTEGER NOT NULL,
    dataset_sha256 TEXT NOT NULL,
    quote_count INTEGER NOT NULL,
    first_us INTEGER NOT NULL,
    last_us INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    dataset_id TEXT NOT NULL REFERENCES datasets(id),
    dataset_sha256 TEXT NOT NULL,
    quote_count INTEGER NOT NULL,
    first_us INTEGER NOT NULL,
    last_us INTEGER NOT NULL,
    PRIMARY KEY (dataset_id, dataset_sha256)
);
CREATE TABLE IF NOT EXISTS imports (
    dataset_id TEXT NOT NULL REFERENCES datasets(id),
    input_sha256 TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    input_format TEXT NOT NULL,
    input_rows INTEGER NOT NULL,
    dataset_sha256 TEXT NOT NULL,
    PRIMARY KEY (dataset_id, input_sha256, source_ref, input_format)
);
"""
_CATALOG = "catalog.sqlite3"
_RECORD = Struct(">qqqq")
_ID = re.compile(r"[a-f0-9]{24}")
_SHA = re.compile(r"[a-f0-9]{64}")


def market_data_root() -> Path:
    configured = os.environ.get("MIMIR_MARKET_DATA_DIR")
    if configured:
        return Path(configured).expanduser()
    from vibe_trade.user_config import user_config_dir
    return user_config_dir() / "market-data"


def connect_quotes(temp_directory: Path):
    import duckdb

    return duckdb.connect(config={
        "autoinstall_known_extensions": "false",
        "autoload_known_extensions": "false",
        "threads": "2",
        "memory_limit": "256MB",
        "temp_directory": str(temp_directory),
    })


def _metadata(row: sqlite3.Row) -> dict:
    fields = dict(row)
    fields["synthetic"] = bool(fields["synthetic"])
    fields["start"] = iso_utc(fields.pop("first_us"))
    fields["end"] = iso_utc(fields.pop("last_us"))
    return fields


class QuoteStore:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def _writer(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        catalog = sqlite3.connect(self.root / _CATALOG, timeout=30)
        try:
            catalog.row_factory = sqlite3.Row
            catalog.execute("PRAGMA foreign_keys=ON")
            catalog.execute("PRAGMA journal_mode=WAL")
            catalog.executescript(_SCHEMA)
        except BaseException:
            catalog.close()
            raise
        return catalog

    def _reader(self):
        catalog = sqlite3.connect((self.root / _CATALOG).as_uri() + "?mode=ro", uri=True)
        catalog.row_factory = sqlite3.Row
        return catalog

    def list_datasets(self) -> list[dict]:
        if not (self.root / _CATALOG).is_file():
            return []
        with closing(self._reader()) as catalog:
            return [_metadata(row) for row in catalog.execute("SELECT * FROM datasets ORDER BY source, venue, id")]

    def get_dataset(self, dataset_id: str, snapshot: str | None = None) -> dict:
        if snapshot is not None and not _SHA.fullmatch(snapshot):
            raise QuoteDataError("Use the 64-character snapshot SHA-256.")
        if _ID.fullmatch(dataset_id) and (self.root / _CATALOG).is_file():
            with closing(self._reader()) as catalog:
                if snapshot is None:
                    row = catalog.execute("SELECT * FROM datasets WHERE id = ?", (dataset_id,)).fetchone()
                else:
                    row = catalog.execute("""
                        SELECT d.id, d.instrument, d.source, d.venue, d.precision, d.synthetic,
                            s.dataset_sha256, s.quote_count, s.first_us, s.last_us
                        FROM datasets d JOIN snapshots s ON d.id = s.dataset_id
                        WHERE d.id = ? AND s.dataset_sha256 = ?
                    """, (dataset_id, snapshot)).fetchone()
                if row is not None:
                    return _metadata(row)
        raise QuoteDataError("Imported dataset or snapshot not found.")

    def history(self, dataset_id: str) -> list[dict]:
        self.get_dataset(dataset_id)
        with closing(self._reader()) as catalog:
            return [dict(row) for row in catalog.execute(
                "SELECT * FROM imports WHERE dataset_id = ? ORDER BY input_sha256, source_ref, input_format",
                (dataset_id,),
            )]

    def snapshot_path(self, dataset_id: str, digest: str) -> Path:
        if not _ID.fullmatch(dataset_id) or not _SHA.fullmatch(digest):
            raise QuoteDataError("Invalid snapshot identity.")
        return self.root / dataset_id / f"{digest}.parquet"

    def import_csv(self, file: Path, *, instrument: str, source: str, venue: str, precision: int,
                   source_ref: str, input_format: str = "csv", synthetic: bool = False) -> dict:
        if gold_symbol(instrument) != XAUUSD:
            raise QuoteDataError("This quote library supports XAUUSD spot/CFD only. GC=F is a separate futures instrument.")
        source, venue, source_ref = source.strip(), venue.strip(), source_ref.strip()
        for name, value, limit in (("Source", source, 100), ("Venue", venue, 100), ("Source reference", source_ref, 500)):
            if not value or len(value) > limit or not value.isprintable():
                raise QuoteDataError(f"{name} must contain 1–{limit} printable characters.")
        if input_format == "dukascopy-csv" and source.casefold() != "dukascopy":
            raise QuoteDataError("Use source Dukascopy with the Dukascopy-style adapter.")
        identity = (XAUUSD, source, venue, precision, int(synthetic))
        dataset_id = sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:24]

        # One writer at a time. Readers retain immutable previous snapshots.
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".import-", dir=self.root) as staged:
            directory = Path(staged)
            normalized, input_hash, input_rows = normalize_csv(file, directory, precision, input_format)
            with closing(self._writer()) as catalog, catalog, connect_quotes(directory / "spill") as quotes:
                catalog.execute("BEGIN IMMEDIATE")
                previous = catalog.execute("SELECT * FROM datasets WHERE id = ?", (dataset_id,)).fetchone()
                if previous and tuple(previous[key] for key in ("instrument", "source", "venue", "precision", "synthetic")) != identity:
                    raise QuoteDataError("Dataset identity collides with another feed.")

                # Use parameters for both imported and catalog-derived paths.
                quotes.execute("""CREATE TEMP TABLE incoming AS SELECT * FROM read_csv(
                    ?, header=false, auto_detect=false, delim=',',
                    columns={'ts_us':'BIGINT','seq':'BIGINT','bid':'BIGINT','ask':'BIGINT'})""", [str(normalized)])
                if previous:
                    previous_path = self.snapshot_path(dataset_id, previous["dataset_sha256"])
                    quotes.execute("""CREATE TEMP TABLE merged AS
                        SELECT * FROM incoming UNION SELECT * FROM read_parquet(?) ORDER BY ts_us, seq""",
                        [str(previous_path)])
                else:
                    quotes.execute("CREATE TEMP TABLE merged AS SELECT DISTINCT * FROM incoming ORDER BY ts_us, seq")
                conflict = quotes.execute("SELECT ts_us FROM merged GROUP BY ts_us, seq HAVING count(*) > 1 LIMIT 1").fetchone()
                if conflict:
                    raise QuoteDataError(f"Conflicting quotes at {iso_utc(conflict[0])}. Provide stable source sequences or use a separate feed.")
                count, first, last = quotes.execute("SELECT count(*), min(ts_us), max(ts_us) FROM merged").fetchone()
                digest = self._content_hash(quotes, precision)
                snapshot = self.snapshot_path(dataset_id, digest)
                if not snapshot.is_file():
                    output = directory / "snapshot.parquet"
                    quotes.sql("SELECT * FROM merged ORDER BY ts_us, seq").write_parquet(
                        str(output), compression="zstd", row_group_size=65_536,
                    )
                    snapshot.parent.mkdir(mode=0o700, exist_ok=True)
                    # Publish the data before the database pointer. A crash can leave
                    # an orphan file, but cannot point readers at a partial snapshot.
                    with output.open("rb") as staged_file:
                        os.fsync(staged_file.fileno())
                    os.replace(output, snapshot)
                    if os.name == "posix":
                        for parent in (snapshot.parent, self.root):
                            fd = os.open(parent, os.O_RDONLY)
                            try:
                                os.fsync(fd)
                            finally:
                                os.close(fd)
                catalog.execute("""INSERT INTO datasets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET dataset_sha256=excluded.dataset_sha256,
                    quote_count=excluded.quote_count, first_us=excluded.first_us, last_us=excluded.last_us""",
                    (dataset_id, *identity, digest, count, first, last))
                catalog.execute("INSERT OR IGNORE INTO snapshots VALUES (?, ?, ?, ?, ?)",
                                (dataset_id, digest, count, first, last))
                catalog.execute("INSERT OR IGNORE INTO imports VALUES (?, ?, ?, ?, ?, ?)",
                                (dataset_id, input_hash, source_ref, input_format, input_rows, digest))
            added = count - (previous["quote_count"] if previous else 0)
        return {
            **self.get_dataset(dataset_id), "dataset_sha256": digest, "quote_count": count,
            "start": iso_utc(first), "end": iso_utc(last), "input_sha256": input_hash,
            "input_rows": input_rows, "added": added, "duplicates": input_rows - added,
        }

    @staticmethod
    def _content_hash(quotes, precision: int) -> str:
        digest = sha256(b"mimir-xauusd-quotes/v1\x00" + bytes([precision]))
        ordered = quotes.execute("SELECT ts_us, seq, bid, ask FROM merged ORDER BY ts_us, seq")
        while rows := ordered.fetchmany(65_536):
            digest.update(b"".join(_RECORD.pack(*row) for row in rows))
        return digest.hexdigest()
