"""Use the private strategy registry and evaluations offline."""

import json
from pathlib import Path
from typing import Literal

import typer

from core.data.quote_store import QuoteStore, market_data_root
from core.governance.schema import Evaluation, Qualification, Registration, Transition
from core.governance.store import Registry

governance_app = typer.Typer(no_args_is_help=True, help="Register and evaluate research strategies offline.")
INPUTS = {"register": Registration, "transition": Transition, "qualify": Qualification, "evaluate": Evaluation}


def registry():
    return Registry(QuoteStore(market_data_root()))


def output(value):
    typer.echo(json.dumps(value, indent=2, ensure_ascii=False))


@governance_app.command()
def submit(action: Literal["register", "transition", "qualify", "evaluate"], spec: Path):
    """Submit a versioned JSON operation and print the immutable result."""
    try:
        with spec.open("rb") as stream:
            raw = stream.read(512 * 1024 + 1)
        if len(raw) > 512 * 1024:
            raise ValueError("Governance request exceeds 512 KiB.")
        output(getattr(registry(), action)(INPUTS[action].model_validate_json(raw)))
    except (OSError, ValueError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


@governance_app.command()
def strategies():
    """List registered definitions and lifecycle histories."""
    output(registry().strategies())


@governance_app.command()
def show(evaluation_id: str):
    """Export an immutable evaluation."""
    try:
        output(registry().get_evaluation(evaluation_id))
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
