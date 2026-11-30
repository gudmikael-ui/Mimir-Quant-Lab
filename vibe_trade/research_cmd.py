"""Offline strategy research commands."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import typer

from core.data.quote_store import QuoteStore, market_data_root
from core.execution.engine import wire
from core.research.presets import PRESETS
from core.research.runner import run_research
from core.research.schema import ResearchRequest

research_app = typer.Typer(help="Run canonical strategy research offline.", no_args_is_help=True)


@research_app.command()
def presets():
    """Print editable, unvalidated strategy hypotheses."""
    typer.echo(json.dumps([wire(item.model_dump()) for item in PRESETS], indent=2))


def archive_result(directory: Path, result: dict, content: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"mimir-research-{result['result_sha256']}.json"
    encoded = content.encode("utf-8")
    with TemporaryDirectory(dir=directory) as temporary:
        candidate = Path(temporary) / "result.json"
        candidate.write_bytes(encoded)
        try:
            path.hardlink_to(candidate)
        except FileExistsError:
            if (path.is_symlink() or not path.is_file() or path.stat().st_size != len(encoded)
                    or path.read_bytes() != encoded):
                raise ValueError("Existing research artifact does not match its content address.") from None


@research_app.command()
def run(spec: Path = typer.Argument(..., exists=True, dir_okay=False),
        archive: Path | None = typer.Option(None, "--archive", file_okay=False,
                                           help="Also archive the result under its SHA-256 without overwriting.")):
    """Read a research manifest and write the content-addressed JSON result."""
    try:
        with spec.open("rb") as stream:
            data = stream.read(512 * 1024 + 1)
        if len(data) > 512 * 1024:
            raise ValueError("Research spec exceeds 512 KiB.")
        outcome = run_research(QuoteStore(market_data_root()), ResearchRequest.model_validate_json(data))
        content = json.dumps(outcome, indent=2, ensure_ascii=False)
        if archive is not None:
            archive_result(archive, outcome, content)
        typer.echo(content)
    except (ValueError, OSError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
