"""Deterministic parsers for explicitly authorized local quote files."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import re
from typing import BinaryIO

UTC = timezone.utc
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
ISO_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})")
DUKAS_TIME = re.compile(r"\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?: GMT[+-]\d{4})?")
PRICE = re.compile(r"\d{1,12}(?:\.\d{1,8})?")
SAFE_INTEGER = 2**53 - 1


class QuoteDataError(ValueError):
    """Invalid quote input or unavailable local market data."""


def epoch_us(value: datetime) -> int:
    delta = value.astimezone(UTC) - EPOCH
    return delta // timedelta(microseconds=1)


def iso_utc(timestamp: int) -> str:
    return (EPOCH + timedelta(microseconds=timestamp)).isoformat().replace("+00:00", "Z")


def parse_timestamp(value: str, *, dukascopy: bool = False) -> int:
    if ISO_TIME.fullmatch(value):
        if not value.endswith("Z") and (int(value[-5:-3]) >= 24 or int(value[-2:]) >= 60):
            raise QuoteDataError("Invalid timestamp offset.")
        # fromisoformat on Python 3.10 does not understand the Z suffix.
        parsed = datetime.fromisoformat(value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else ""))
    elif dukascopy and DUKAS_TIME.fullmatch(value):
        date, separator, offset = value.partition(" GMT")
        if separator and (int(offset[1:3]) >= 24 or int(offset[3:]) >= 60):
            raise QuoteDataError("Invalid timestamp offset.")
        # This adapter only accepts headers explicitly labeled UTC/GMT.
        pattern = "%d.%m.%Y %H:%M:%S" + (".%f" if "." in date.split(" ")[1] else "")
        parsed = datetime.strptime(date + (offset if separator else "+0000"), pattern + "%z")
    else:
        raise QuoteDataError("Use an explicit timezone and at most six fractional timestamp digits.")
    result = epoch_us(parsed)
    if not 0 <= result < 7_258_118_400_000_000:  # 1970 through 2199, inclusive.
        raise QuoteDataError("Quote timestamp outside the supported 1970–2199 range.")
    return result


def _scaled_price(value: str, precision: int) -> int:
    if not PRICE.fullmatch(value):
        raise QuoteDataError("Prices must be positive decimal numbers without exponents.")
    whole, _, fraction = value.partition(".")
    if len(fraction.rstrip("0")) > precision:
        raise QuoteDataError("A price exceeds the declared precision.")
    result = int(whole) * 10**precision + int(fraction[:precision].ljust(precision, "0") or "0")
    if not 0 < result <= SAFE_INTEGER:
        raise QuoteDataError("Scaled prices must be positive and within the exact integer range.")
    return result


def _stage_input(source: BinaryIO, destination: Path) -> str:
    digest = sha256()
    with destination.open("wb") as copied:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
            copied.write(chunk)
    return digest.hexdigest()


def normalize_csv(path: Path, directory: Path, precision: int, input_format: str) -> tuple[Path, str, int]:
    """Normalize the exact bytes hashed, from either canonical or Dukascopy-style CSV."""
    if not 0 <= precision <= 8:
        raise QuoteDataError("Precision must be between 0 and 8.")
    if input_format not in {"csv", "dukascopy-csv"}:
        raise QuoteDataError("Use csv or dukascopy-csv as the input format.")
    raw = directory / "input.csv"
    with path.open("rb") as source:
        digest = _stage_input(source, raw)
    normalized = directory / "normalized.csv"
    count = 0
    is_dukas = input_format == "dukascopy-csv"
    try:
        with raw.open(encoding="utf-8-sig", newline="") as stream, normalized.open("w", encoding="ascii", newline="") as out:
            reader = csv.reader(stream, strict=True)
            writer = csv.writer(out, lineterminator="\n")
            fields = [field.strip().lower() for field in next(reader, [])]
            times = [name for name in (("gmt time", "time (utc)") if is_dukas else ("timestamp",)) if name in fields]
            if len(fields) != len(set(fields)) or len(times) != 1 or not {"bid", "ask"} <= set(fields):
                raise QuoteDataError("CSV needs unique timestamp (explicit UTC/GMT header for Dukascopy), bid and ask columns.")
            indexes = {name: fields.index(name) for name in (times[0], "bid", "ask")}
            sequence = fields.index("sequence") if "sequence" in fields else None
            for row in reader:
                if not row:
                    continue
                try:
                    if len(row) != len(fields):
                        raise QuoteDataError("Row does not match the header.")
                    ts = parse_timestamp(row[indexes[times[0]]].strip(), dukascopy=is_dukas)
                    bid = _scaled_price(row[indexes["bid"]].strip(), precision)
                    ask = _scaled_price(row[indexes["ask"]].strip(), precision)
                    if ask < bid:
                        raise QuoteDataError("Ask is below bid.")
                    seq = row[sequence].strip() if sequence is not None else "0"
                    if not re.fullmatch(r"[0-9]{1,9}", seq):
                        raise QuoteDataError("Sequence must be an integer from 0 to 999999999.")
                except ValueError as exc:
                    raise QuoteDataError(f"CSV line {reader.line_num}: {exc}") from None
                writer.writerow((ts, int(seq), bid, ask))
                count += 1
    except (csv.Error, UnicodeError) as exc:
        raise QuoteDataError("Input must be a valid UTF-8 comma-separated file.") from exc
    if not count:
        raise QuoteDataError("CSV contains no quotes.")
    return normalized, digest, count
