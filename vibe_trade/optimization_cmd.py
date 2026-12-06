"""Offline experiment lifecycle commands."""

import json
from pathlib import Path

import typer

from core.data.quote_store import QuoteStore, market_data_root
from core.optimization.schema import Experiment
from core.optimization.store import Optimizer

optimization_app = typer.Typer(no_args_is_help=True, help="Run local checkpointed walk-forward experiments.")


def invoke(method, *values):
    try:
        return getattr(Optimizer(QuoteStore(market_data_root())), method)(*values)
    except (ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


def output(value):
    typer.echo(json.dumps(value, indent=2, ensure_ascii=False))


@optimization_app.command()
def start(spec: Path):
    """Create or return an experiment from a JSON specification."""
    try:
        with spec.open("rb") as stream:
            data = stream.read(512 * 1024 + 1)
        if len(data) > 512 * 1024:
            raise ValueError("Optimization spec exceeds 512 KiB.")
        plan = Experiment.model_validate_json(data)
    except (ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    output(invoke("start", plan))


@optimization_app.command()
def run(experiment_id: str):
    """Resume until completion. Interrupt between durable batches."""
    while True:
        state = invoke("step", experiment_id)
        if state["status"] == "complete":
            output(state)
            return
        typer.echo(f'{state["completed_jobs"]} tasks checkpointed', err=True)


@optimization_app.command()
def show(experiment_id: str):
    """Export the manifest and any completed results."""
    output(invoke("get", experiment_id))


@optimization_app.command()
def holdout(experiment_id: str):
    """Explicitly reveal a qualified finalist's reserved holdout once."""
    output(invoke("reveal", experiment_id))
