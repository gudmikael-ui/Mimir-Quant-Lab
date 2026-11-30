"""
Pattern detection router.

Provides pattern detection script generation from hypotheses.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from core.agents.request_budget import run_blocking
from core.agents.pattern_agent import PatternAgent
from services.api.models import (
    GeneratePatternRequest,
    GeneratePatternResponse,
    RunPatternRequest,
)
from services.api.store import store

from services.api.security import reject_legacy_script

router = APIRouter(tags=["patterns"])

_pattern_agent = PatternAgent()


@router.post("/generate-pattern", response_model=GeneratePatternResponse)
async def generate_pattern(request: GeneratePatternRequest) -> GeneratePatternResponse:
    """
    Generate a pattern detection script from a natural-language hypothesis.

    Requires a valid dataset_id to confirm the dataset exists. Uses the
    PatternAgent to produce an executable Python script.
    """
    df = store.get_dataframe(request.dataset_id)
    if df is None:
        raise HTTPException(status_code=404, detail=f"Dataset '{request.dataset_id}' not found.")

    try:
        result = await run_blocking(_pattern_agent.generate, request.hypothesis)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Pattern generation failed: {exc}",
        )

    return GeneratePatternResponse(
        script=result["script"],
        explanation=result["explanation"],
        parameters=result["parameters"],
        indicators_used=result.get("indicators_used", []),
    )


@router.post("/run-pattern", responses={403: {"description": "Script execution disabled"}})
async def run_pattern(request: RunPatternRequest):
    """Reject server-side execution of HTTP-supplied Python."""
    reject_legacy_script("Server-side Python is disabled. Create or convert the pattern to JavaScript and use Run in the Code tab.")
