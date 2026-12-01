"""Read and verify a bounded immutable quote tape without contacting a provider."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from struct import Struct
from tempfile import TemporaryDirectory

from core.data.quote_import import SAFE_INTEGER, QuoteDataError, parse_timestamp
from core.data.quote_store import QuoteStore, connect_quotes
from core.execution.models import MAX_QUOTES, MAX_SNAPSHOT_QUOTES, BrokerProfile, ExecutionRequest
from core.agents.request_budget import request_budget

RECORD = Struct(">qqqq")


class ExecutionError(ValueError):
    """Unsuitable data or invalid execution instructions."""


@dataclass(frozen=True)
class Quote:
    ts: int
    seq: int
    bid: Decimal
    ask: Decimal

    @property
    def key(self) -> tuple[int, int]:
        return self.ts, self.seq


def check_budget() -> None:
    budget = request_budget.get()
    if budget and budget.remaining() <= 0:
        raise ExecutionError("Execution budget exceeded. Choose a smaller tape.")


def load_tape(store: QuoteStore, request: ExecutionRequest, profile: BrokerProfile, *, check_gaps=True):
    data = store.get_dataset(request.dataset_id, request.snapshot_sha256)
    if data["instrument"] != "XAUUSD" or data["quote_count"] > MAX_SNAPSHOT_QUOTES:
        raise ExecutionError("Use an XAUUSD quote snapshot of at most 2,000,000 records.")
    start, end = parse_timestamp(request.start), parse_timestamp(request.end)
    if start >= end:
        raise ExecutionError("Start must precede end.")
    path = store.snapshot_path(request.dataset_id, request.snapshot_sha256)
    if not path.is_file():
        raise QuoteDataError("The pinned quote snapshot is missing.")

    digest = sha256(b"mimir-xauusd-quotes/v1\x00" + bytes([data["precision"]]))
    scale = Decimal(10) ** -data["precision"]
    previous_key: tuple[int, int] | None = None
    count = 0
    tape = []
    with TemporaryDirectory(prefix="mimir-execution-") as directory, connect_quotes(Path(directory)) as db:
        result = db.execute("SELECT ts_us, seq, bid, ask FROM read_parquet(?) ORDER BY ts_us, seq", [str(path)])
        while batch := result.fetchmany(16_384):
            check_budget()
            for ts, seq, bid, ask in batch:
                key = ts, seq
                if (not all(type(value) is int for value in (ts, seq, bid, ask))
                        or not 0 <= ts < 7_258_118_400_000_000
                        or not 0 <= seq <= 999_999_999 or not 0 < bid <= ask <= SAFE_INTEGER
                        or (previous_key is not None and key <= previous_key)):
                    raise ExecutionError("Snapshot contains invalid, crossed or duplicate quote records.")
                previous_key = key
                count += 1
                if count > MAX_SNAPSHOT_QUOTES:
                    raise ExecutionError("Snapshot exceeds the verification budget.")
                digest.update(RECORD.pack(ts, seq, bid, ask))
                if start <= ts <= end:
                    if len(tape) >= MAX_QUOTES:
                        raise ExecutionError("Execution window exceeds 50,000 quotes.")
                    if check_gaps and tape and ts - tape[-1].ts > profile.max_quote_gap_seconds * 1_000_000:
                        raise ExecutionError("Execution window exceeds the profile's maximum quote gap.")
                    tape.append(Quote(ts, seq, bid * scale, ask * scale))
    if digest.hexdigest() != request.snapshot_sha256 or count != data["quote_count"]:
        raise ExecutionError("Quote snapshot does not match the pinned content hash or count.")
    if len(tape) < 2 or tape[0].ts != start or tape[-1].ts != end:
        raise ExecutionError("Start and end must both be observed quote timestamps in the pinned snapshot.")
    return data, tape
