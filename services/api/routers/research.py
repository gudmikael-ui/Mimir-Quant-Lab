"""Private canonical strategy research with no executable user input."""

from fastapi import APIRouter, HTTPException

from core.agents.request_budget import run_blocking
from core.data.quote_store import QuoteStore, market_data_root
from core.execution.engine import wire
from core.execution.models import PROFILES
from core.research.presets import PRESETS
from core.research.runner import run_research
from core.research.schema import RESEARCH_VERSION, ResearchRequest

router = APIRouter(prefix="/research", tags=["canonical-research"])


@router.get("/presets")
async def presets():
    return {"version": RESEARCH_VERSION, "strategies": [wire(item.model_dump()) for item in PRESETS],
            "profiles": list(PROFILES)}


@router.post("/run")
async def run(request: ResearchRequest):
    try:
        return await run_blocking(run_research, QuoteStore(market_data_root()), request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
