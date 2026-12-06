"""Offline operator commands for the XAUUSD market-data library."""

import json
from pathlib import Path

import typer

from core.data.quote_import import QuoteDataError
from core.data.quote_query import query_bars
from core.data.quote_store import QuoteStore, market_data_root

market_data_app = typer.Typer(help="Import and query authorized local XAUUSD bid/ask data.", no_args_is_help=True)


def _output(result) -> None:
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@market_data_app.command("import")
def import_ledger(
    file: Path = typer.Argument(..., exists=True, dir_okay=False),
    source: str = typer.Option(..., help="Feed provider, for example Dukascopy."),
    venue: str = typer.Option(..., help="Venue or quote stream identifier."),
    precision: int = typer.Option(..., min=0, max=8, help="Decimal places documented for the feed."),
    source_ref: str = typer.Option(..., help="Public source URL or local provenance reference. Omit credentials."),
    instrument: str = typer.Option("XAUUSD"),
    input_format: str = typer.Option("csv", "--format", help="csv or dukascopy-csv."),
    synthetic: bool = typer.Option(False, help="Mark a fixture as synthetic so auto-fetch excludes it."),
):
    """Import source quotes, preserving provenance and a deterministic snapshot hash."""
    try:
        _output(QuoteStore(market_data_root()).import_csv(
            file, instrument=instrument, source=source, venue=venue, precision=precision,
            source_ref=source_ref, input_format=input_format, synthetic=synthetic,
        ))
    except (QuoteDataError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


@market_data_app.command("list")
def list_feeds():
    """List local feeds and their latest versions."""
    _output(QuoteStore(market_data_root()).list_datasets())


@market_data_app.command()
def history(dataset_id: str):
    """List the input hashes and source references recorded for a feed."""
    try:
        _output(QuoteStore(market_data_root()).history(dataset_id))
    except QuoteDataError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


@market_data_app.command()
def bars(dataset_id: str, timeframe: str = "1m", session: str = "all", since: str = "", as_of: str = "",
         limit: int = typer.Option(2_000, min=1, max=50_000),
         snapshot: str = typer.Option("", help="Optional immutable dataset SHA-256.")):
    """Print bid/ask bars and quality flags as JSON. Use ISO times for range options."""
    try:
        _output(query_bars(QuoteStore(market_data_root()), dataset_id, timeframe, session=session,
                           since=since or None, as_of=as_of or None, limit=limit, snapshot=snapshot or None))
    except (QuoteDataError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
