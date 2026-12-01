"""Run and export local Monte Carlo simulations."""

import json
from pathlib import Path

import typer

from core.data.quote_store import QuoteStore, market_data_root
from core.monte_carlo.schema import Simulation
from core.monte_carlo.store import MonteCarlo

monte_carlo_app = typer.Typer(no_args_is_help=True, help="Run ledger-based capital simulations offline.")


def invoke(method, *values):
    try:
        return getattr(MonteCarlo(QuoteStore(market_data_root())), method)(*values)
    except (ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


def output(value):
    typer.echo(json.dumps(value, indent=2, ensure_ascii=False))


@monte_carlo_app.command()
def start(spec: Path):
    """Pin a Monte Carlo manifest from a JSON specification."""
    try:
        with spec.open("rb") as stream:
            data = stream.read(512 * 1024 + 1)
        if len(data) > 512 * 1024:
            raise ValueError("Simulation spec exceeds 512 KiB.")
        plan = Simulation.model_validate_json(data)
    except (ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    output(invoke("start", plan))


@monte_carlo_app.command()
def run(simulation_id: str):
    """Resume in bounded batches. Interrupt between checkpoints."""
    while True:
        state = invoke("step", simulation_id)
        if state["status"] in ("complete", "failed"):
            output(state)
            if state["status"] == "failed":
                raise typer.Exit(1)
            return
        typer.echo(f'{state["completed_paths"]} paths per scenario checkpointed', err=True)


@monte_carlo_app.command()
def show(simulation_id: str):
    """Export progress, the pinned manifest and any completed result."""
    output(invoke("get", simulation_id))
