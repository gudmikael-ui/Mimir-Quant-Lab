"""
Simulation router.

Provides the multi-agent debate and interview endpoints for Simulation mode.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from core.agents.request_budget import run_blocking
from core.engine.dag_orchestrator import DebateOrchestrator
from services.api.models import SimulateRequest, SimulateResponse
from services.api.store import store

from services.api.security import reject_legacy_script

router = APIRouter(tags=["simulation"])


# ---------------------------------------------------------------------------
# Multi-Agent Debate models
# ---------------------------------------------------------------------------

class DebateRequest(BaseModel):
    dataset_id: str = Field(..., description="UUID of the uploaded dataset")
    bars_count: int = Field(default=100, ge=10, le=500)
    context: str = Field(default="", description="Research report text or user context to generate specialized agent personas")


# --- Response models for v2 social simulation ---

class EntityResponse(BaseModel):
    id: str
    name: str
    role: str
    background: str
    bias: str
    personality: str
    # Extended metadata (previously dropped in response)
    stance: Optional[str] = None              # bull / bear / neutral / observer
    influence: Optional[float] = None         # 0.5 - 3.0
    specialization: Optional[str] = None      # technical / macro / fundamental / etc.
    tools: List[str] = []                     # Tools this entity can use


class DiscussionMessageResponse(BaseModel):
    id: str
    round: int
    entity_id: str
    entity_name: str
    entity_role: str
    content: str
    sentiment: float
    price_prediction: Optional[float] = None
    agreed_with: List[str] = []
    disagreed_with: List[str] = []
    is_chart_support: bool = False
    # Tool usage tracking — which tools this agent called and what they returned
    tools_used: List[str] = []
    tool_results: Dict[str, str] = {}


class SummaryResponse(BaseModel):
    consensus_direction: str
    confidence: float
    key_arguments: List[str]
    dissenting_views: List[str]
    price_targets: Dict[str, float]
    risk_factors: List[str]
    recommendation: Dict[str, Any]


class AssetInfoResponse(BaseModel):
    asset_class: str
    asset_name: str
    description: str
    price_drivers: List[str]


class MarketContextResponse(BaseModel):
    """Stage 1 output — structured knowledge from the OHLC data."""
    market_regime: Optional[str] = None
    key_price_levels: Dict[str, Any] = {}      # {strong_resistance, strong_support, recent_pivot}
    technical_signals: List[str] = []
    volume_analysis: Optional[str] = None
    key_themes: List[str] = []
    risk_events: List[str] = []


class AgentResearchFinding(BaseModel):
    iteration: int
    query: str
    reasoning: str
    tool: str
    result: str


class ConvergenceDataPoint(BaseModel):
    round: int
    sentiment: float


class RunEvent(BaseModel):
    """A notable event during the debate run (error, timeout, warning).
    Surfaced to the UI so the user can see what happened without reading
    server logs.
    """
    timestamp: str                              # "2026-04-17T15:23:45"
    level: str                                  # info | warn | error
    stage: str                                  # stage1 / stage1.5 / stage2 / stage3 / stage4 / stage5
    message: str                                # human-readable description


class DebateResponse(BaseModel):
    debate_id: str
    asset_info: AssetInfoResponse
    entities: List[EntityResponse]
    thread: List[DiscussionMessageResponse]
    total_rounds: int
    summary: SummaryResponse
    bars_analyzed: int
    symbol: str
    # Extended pipeline data (previously not exposed)
    market_context: Optional[MarketContextResponse] = None
    data_feeds: Dict[str, str] = {}            # general, technical, volume, quant, macro, structure
    agent_research: Dict[str, List[AgentResearchFinding]] = {}  # entity_id -> findings
    convergence_timeline: List[ConvergenceDataPoint] = []       # per-round sentiment
    intel_briefing: Dict[str, Any] = {}        # full intel briefing
    cross_exam_results: List[Dict[str, Any]] = []  # full cross-exam results
    # Errors / timeouts / warnings that fired during the run
    events: List[RunEvent] = []


# ---------------------------------------------------------------------------
# Debate endpoint (v2 — social simulation)
# ---------------------------------------------------------------------------

def _normalize_confidence(raw: float | int) -> float:
    """Normalize confidence to 0-100 scale. LLMs sometimes return 0.72 instead of 72."""
    val = float(raw)
    if val <= 1.0:
        # 0-1 scale → multiply to 0-100
        return round(val * 100, 1)
    return round(min(val, 100), 1)


def _sanitize_message(m: dict) -> dict:
    """Clean LLM-generated message fields so they pass Pydantic validation."""
    pp = m.get("price_prediction")
    if pp is not None:
        if isinstance(pp, str):
            # Handle ranges like "65000-70000" → take the midpoint
            pp = pp.replace(",", "").replace("$", "").strip()
            if "-" in pp and not pp.startswith("-"):
                parts = pp.split("-")
                try:
                    pp = (float(parts[0]) + float(parts[1])) / 2
                except (ValueError, IndexError):
                    pp = None
            else:
                try:
                    pp = float(pp)
                except ValueError:
                    pp = None
        elif not isinstance(pp, (int, float)):
            pp = None
    m = {**m, "price_prediction": pp}
    # Ensure list fields are actually lists
    for key in ("agreed_with", "disagreed_with"):
        v = m.get(key)
        if v is None:
            m[key] = []
        elif isinstance(v, str):
            m[key] = [v] if v else []
    return m


@router.post("/debate", response_model=DebateResponse)
async def run_debate(request: DebateRequest) -> DebateResponse:
    """Run the full social simulation: classify → generate entities → 5-round debate → summary."""
    df = store.get_dataframe(request.dataset_id)
    if df is None:
        raise HTTPException(status_code=404, detail=f"Dataset '{request.dataset_id}' not found.")

    tail = df.tail(request.bars_count)
    bars: List[Dict[str, Any]] = tail.to_dict("records")
    if not bars:
        raise HTTPException(status_code=422, detail="Dataset has no bars.")

    # Extract symbol from metadata
    raw_name = "Unknown"
    meta = store.get_metadata(request.dataset_id)
    if meta:
        if isinstance(meta, dict):
            raw_name = meta.get("symbol") or meta.get("filename", "Unknown")
        elif hasattr(meta, "symbol") and meta.symbol:
            raw_name = meta.symbol

    # Use the AssetClassifier (LLM) to decode the real asset name from the dataset name
    symbol = raw_name

    orchestrator = DebateOrchestrator()
    # Hard ceiling so the endpoint can't hang indefinitely. A full 50-persona
    # × 30-round run takes ~10-20 min under normal load; 45 min gives comfort
    # margin for slow providers without letting a wedged call stall forever.
    # The per-LLM-call and per-speaker timeouts inside the orchestrator will
    # normally catch stalls well before this outer fuse fires.
    debate_timeout_s = int(os.environ.get("DEBATE_TIMEOUT_S", "2700"))
    try:
        results = await asyncio.wait_for(
            orchestrator.run(bars, symbol, report_text=request.context or ""),
            timeout=debate_timeout_s,
        )
    except asyncio.TimeoutError:
        # Include whatever events were accumulated before the stall so the
        # user has context. The orchestrator instance still has them on
        # self.run_events even though run() never returned.
        partial_events = [
            {
                "timestamp": e.get("timestamp", ""),
                "level": e.get("level", "info"),
                "stage": e.get("stage", ""),
                "message": e.get("message", ""),
            }
            for e in (orchestrator.run_events or [])
        ]
        raise HTTPException(
            status_code=504,
            detail={
                "error": "debate_timeout",
                "message": (
                    f"Debate exceeded {debate_timeout_s}s ({debate_timeout_s//60} min) "
                    "wall-clock budget. The LLM provider is likely stalling or "
                    "rate-limiting. Try a smaller dataset or retry in a few minutes."
                ),
                "timeout_seconds": debate_timeout_s,
                "events": partial_events,
            },
        )
    except Exception as err:  # noqa: BLE001
        # Any other unhandled failure inside the pipeline — surface events +
        # error details so the user can see what went wrong.
        import traceback
        traceback.print_exc()
        partial_events = [
            {
                "timestamp": e.get("timestamp", ""),
                "level": e.get("level", "info"),
                "stage": e.get("stage", ""),
                "message": e.get("message", ""),
            }
            for e in (orchestrator.run_events or [])
        ]
        raise HTTPException(
            status_code=500,
            detail={
                "error": "debate_failed",
                "message": f"{type(err).__name__}: {str(err)[:500]}",
                "events": partial_events,
            },
        )

    ai = results["asset_info"]
    ctx = results.get("market_context", {}) or {}

    # Build market_context response
    market_context_response = MarketContextResponse(
        market_regime=ctx.get("market_regime"),
        key_price_levels=ctx.get("key_price_levels", {}),
        technical_signals=ctx.get("technical_signals", []),
        volume_analysis=ctx.get("volume_analysis"),
        key_themes=ctx.get("key_themes", []),
        risk_events=ctx.get("risk_events", []),
    )

    # Convert agent_research findings to Pydantic models
    agent_research: Dict[str, List[AgentResearchFinding]] = {}
    for eid, findings in (results.get("agent_research", {}) or {}).items():
        agent_research[eid] = [
            AgentResearchFinding(
                iteration=f.get("iteration", 0),
                query=f.get("query", ""),
                reasoning=f.get("reasoning", ""),
                tool=f.get("tool", ""),
                result=f.get("result", "")[:3000],  # Cap length
            )
            for f in findings
        ]

    # Convergence timeline
    convergence = [
        ConvergenceDataPoint(round=p.get("round", 0), sentiment=p.get("sentiment", 0))
        for p in (results.get("convergence_timeline", []) or [])
    ]

    return DebateResponse(
        debate_id=str(uuid.uuid4()),
        asset_info=AssetInfoResponse(
            asset_class=ai.get("asset_class", "unknown"),
            asset_name=ai.get("asset_name", symbol),
            description=ai.get("description", ""),
            price_drivers=ai.get("price_drivers", []),
        ),
        entities=[
            EntityResponse(
                id=e.get("id", ""),
                name=e.get("name", ""),
                role=e.get("role", ""),
                background=e.get("background", ""),
                bias=e.get("bias", "neutral"),
                personality=e.get("personality", ""),
                stance=e.get("stance"),
                influence=e.get("influence"),
                specialization=e.get("specialization"),
                tools=e.get("tools", []),
            )
            for e in results["entities"]
        ],
        thread=[DiscussionMessageResponse(**_sanitize_message(m)) for m in results["thread"]],
        total_rounds=results["total_rounds"],
        summary=SummaryResponse(
            consensus_direction=results["summary"].get("consensus_direction", "NEUTRAL"),
            confidence=_normalize_confidence(results["summary"].get("confidence", 50)),
            key_arguments=results["summary"].get("key_arguments", []),
            dissenting_views=results["summary"].get("dissenting_views", []),
            price_targets=results["summary"].get("price_targets", {}),
            risk_factors=results["summary"].get("risk_factors", []),
            recommendation=results["summary"].get("recommendation", {}),
        ),
        bars_analyzed=len(bars),
        symbol=symbol,
        market_context=market_context_response,
        data_feeds=results.get("data_feeds", {}),
        agent_research=agent_research,
        convergence_timeline=convergence,
        intel_briefing=results.get("intel_briefing", {}),
        cross_exam_results=results.get("cross_exam_results", []),
        events=[
            RunEvent(
                timestamp=e.get("timestamp", ""),
                level=e.get("level", "info"),
                stage=e.get("stage", ""),
                message=e.get("message", ""),
            )
            for e in (results.get("events", []) or [])
        ],
    )


# ---------------------------------------------------------------------------
# Interview endpoint — on-demand Q&A with a specific agent
# ---------------------------------------------------------------------------

class InterviewHistoryTurn(BaseModel):
    role: str  # "user" or "agent"
    content: str


class InterviewRequest(BaseModel):
    agent_id: str
    agent_name: str
    agent_role: str
    agent_background: str = ""
    agent_bias: str = "neutral"
    agent_personality: str = ""
    asset_name: str = "the asset"
    asset_class: str = "unknown"
    previous_positions: List[str] = []
    question: str
    interview_history: List[InterviewHistoryTurn] = []


class InterviewResponse(BaseModel):
    agent_id: str
    response: str
    sentiment: float


@router.post("/interview", response_model=InterviewResponse)
async def interview_agent(request: InterviewRequest) -> InterviewResponse:
    """
    Ask a specific debate agent a follow-up question. The agent stays
    in character based on their original persona (name, role, bias,
    personality, background) and can reference their previous debate
    positions.
    """
    from core.agents.simulation_agents import InterviewAgent
    import asyncio

    agent = InterviewAgent()
    entity = {
        "id": request.agent_id,
        "name": request.agent_name,
        "role": request.agent_role,
        "background": request.agent_background,
        "bias": request.agent_bias,
        "personality": request.agent_personality,
    }
    asset_info = {
        "asset_name": request.asset_name,
        "asset_class": request.asset_class,
    }

    history = [{"role": t.role, "content": t.content} for t in request.interview_history]

    result = await run_blocking(
        agent.ask,
        entity,
        asset_info,
        request.previous_positions,
        request.question,
        history,
    )

    return InterviewResponse(
        agent_id=request.agent_id,
        response=result.get("response", ""),
        sentiment=float(result.get("sentiment", 0)),
    )


@router.post("/simulate", response_model=SimulateResponse, responses={403: {"description": "Script execution disabled"}})
async def simulate(request: SimulateRequest) -> SimulateResponse:
    """Reject server-side execution of HTTP-supplied Python."""
    reject_legacy_script("Server-side Python is disabled. Use Playground replay for paper orders, or Run Backtest for a JavaScript strategy.")
