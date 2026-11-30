"""Run a reproducible canonical execution research spec from a local JSON file."""

import json
from pathlib import Path

import typer

from core.data.quote_store import QuoteStore, market_data_root
from core.execution.engine import run_execution, wire
from core.execution.models import ENGINE_VERSION, ExecutionRequest, PROFILES

execution_app = typer.Typer(help="Run the canonical offline quote execution engine.", no_args_is_help=True)


@execution_app.command()
def profiles():
    """List the fictional profiles and engine version."""
    typer.echo(json.dumps({
        "engine_version": ENGINE_VERSION,
        "profiles": wire({name: value.model_dump() for name, value in PROFILES.items()}),
    }, indent=2))


@execution_app.command()
def run(spec: Path = typer.Argument(..., exists=True, dir_okay=False)):
    """Execute a pinned deterministic research spec and print the JSON ledger."""
    try:
        # Match the API's maximum body size without loading unlimited input.
        with spec.open("rb") as stream:
            data = stream.read(512 * 1024 + 1)
        if len(data) > 512 * 1024:
            raise ValueError("Execution spec exceeds 512 KiB.")
        request = ExecutionRequest.model_validate_json(data)
        result = run_execution(QuoteStore(market_data_root()), request)
        typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
