"""
Engine 3 Multi-Agent Orchestration Telemetry & Live SSE Stream Router.
Stores agent runs & saga checkpoints reported by Engine 2 (:8018) in PostgreSQL
without granting agents direct database credentials.
"""
import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.realtime import member_event_bus, orchestration_event_bus
from app.models.operations import SafetyCase
from app.models.wellbeing import AgentExecution, AgentCheckpoint, McpToolInvocation

router = APIRouter(prefix="/api/v1/orchestration", tags=["Multi-Agent Orchestration"])


class AgentExecutionCreate(BaseModel):
    session_id: str
    member_id: str = "member-sanctuary"
    active_node: str = "intake"
    active_tier: int = 1
    triage_score: Optional[int] = None
    is_crisis: bool = False
    safety_case_id: Optional[str] = None
    sentinel_latency_ms: Optional[float] = None
    match_request_id: Optional[str] = None
    matched_listener_name: Optional[str] = None
    saga_status: Optional[str] = None
    source_channel: str = "intake_sse"


@router.post("/executions")
async def record_agent_execution(
    payload: AgentExecutionCreate,
    db: AsyncSession = Depends(get_db),
):
    """Persists a LangGraph execution or saga resume transition into PostgreSQL and emits live SSE."""
    row = AgentExecution(
        id=uuid.uuid4(),
        session_id=payload.session_id,
        member_id=payload.member_id,
        active_node=payload.active_node,
        active_tier=payload.active_tier,
        triage_score=payload.triage_score,
        is_crisis=payload.is_crisis,
        safety_case_id=payload.safety_case_id,
        sentinel_latency_ms=payload.sentinel_latency_ms,
        match_request_id=payload.match_request_id,
        matched_listener_name=payload.matched_listener_name,
        saga_status=payload.saga_status,
        source_channel=payload.source_channel,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)

    event_data = {
        "id": str(row.id),
        "session_id": row.session_id,
        "member_id": row.member_id,
        "active_node": row.active_node,
        "active_tier": row.active_tier,
        "triage_score": row.triage_score,
        "is_crisis": row.is_crisis,
        "safety_case_id": row.safety_case_id,
        "sentinel_latency_ms": float(row.sentinel_latency_ms) if row.sentinel_latency_ms is not None else None,
        "match_request_id": row.match_request_id,
        "matched_listener_name": row.matched_listener_name,
        "saga_status": row.saga_status,
        "source_channel": row.source_channel,
        "created_at": row.created_at.isoformat(),
    }
    orchestration_event_bus.publish(
        "saga_resumed" if row.saga_status == "CONNECTED" else "agent_execution",
        event_data,
    )
    member_event_bus.publish(
        row.member_id,
        "agent_execution",
        event_data,
    )
    return event_data


@router.get("/live")
async def get_live_orchestration_state(
    limit: int = 25,
    db: AsyncSession = Depends(get_db),
):
    """Returns real-time PostgreSQL snapshot of agent executions, MCP invocations, sagas, and safety trips."""
    safe_limit = max(1, min(limit, 50))
    exec_res = await db.execute(
        select(AgentExecution).order_by(desc(AgentExecution.created_at)).limit(safe_limit)
    )
    exec_rows = exec_res.scalars().all()

    mcp_res = await db.execute(
        select(McpToolInvocation).order_by(desc(McpToolInvocation.created_at)).limit(safe_limit)
    )
    mcp_rows = mcp_res.scalars().all()

    total_exec_q = await db.execute(select(func.count(AgentExecution.id)))
    total_mcp_q = await db.execute(select(func.count(McpToolInvocation.id)))
    crisis_q = await db.execute(
        select(func.count(AgentExecution.id)).where(AgentExecution.is_crisis.is_(True))
    )
    open_cases_q = await db.execute(
        select(func.count(SafetyCase.id)).where(SafetyCase.case_state != "closed")
    )

    # Latest saga status per session_id
    latest_saga_by_session: dict[str, dict] = {}
    for e in reversed(exec_rows):
        if e.saga_status:
            latest_saga_by_session[e.session_id] = {
                "session_id": e.session_id,
                "member_id": e.member_id,
                "match_request_id": e.match_request_id,
                "matched_listener_name": e.matched_listener_name,
                "saga_status": e.saga_status,
                "updated_at": e.created_at.isoformat(),
            }

    return {
        "stats": {
            "totalExecutions": total_exec_q.scalar() or 0,
            "totalMcpCalls": total_mcp_q.scalar() or 0,
            "crisisTrips": crisis_q.scalar() or 0,
            "openSafetyCases": open_cases_q.scalar() or 0,
            "suspendedSagas": sum(
                1 for s in latest_saga_by_session.values() if s["saga_status"] == "AWAITING_HUMAN_ACCEPTANCE"
            ),
        },
        "executions": [
            {
                "id": str(e.id),
                "session_id": e.session_id,
                "member_id": e.member_id,
                "active_node": e.active_node,
                "active_tier": e.active_tier,
                "triage_score": e.triage_score,
                "is_crisis": e.is_crisis,
                "safety_case_id": e.safety_case_id,
                "sentinel_latency_ms": float(e.sentinel_latency_ms) if e.sentinel_latency_ms is not None else None,
                "match_request_id": e.match_request_id,
                "matched_listener_name": e.matched_listener_name,
                "saga_status": e.saga_status,
                "source_channel": e.source_channel,
                "created_at": e.created_at.isoformat(),
            }
            for e in exec_rows
        ],
        "mcpInvocations": [
            {
                "id": str(m.id),
                "tool_name": m.tool_name,
                "suite": m.suite,
                "actor_id": m.actor_id,
                "member_id": m.member_id,
                "status": m.status,
                "latency_ms": float(m.latency_ms) if m.latency_ms is not None else None,
                "result_json": m.result_json,
                "created_at": m.created_at.isoformat(),
            }
            for m in mcp_rows
        ],
        "sagas": list(reversed(list(latest_saga_by_session.values()))),
    }


@router.get("/stream")
async def stream_orchestration_events(request: Request):
    """Real-time SSE stream for Multi-Agent Workflow C telemetry & Safety Sentinel trips."""
    queue = orchestration_event_bus.subscribe()

    async def event_generator():
        try:
            init_evt = json.dumps({"type": "connected", "timestamp": datetime.now(timezone.utc).isoformat()})
            yield f"data: {init_evt}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    evt = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"data: {json.dumps(evt)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            orchestration_event_bus.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
        },
    )


class AgentCheckpointUpsert(BaseModel):
    member_id: str = "member-sanctuary"
    state_json: dict = {}
    saga_status: Optional[str] = None
    active_node: str = "intake"
    active_tier: int = 1


@router.put("/checkpoints/{thread_id}")
async def upsert_agent_checkpoint(
    thread_id: str,
    payload: AgentCheckpointUpsert,
    db: AsyncSession = Depends(get_db),
):
    """Persists or updates a LangGraph thread checkpoint in PostgreSQL via Engine 3."""
    res = await db.execute(select(AgentCheckpoint).where(AgentCheckpoint.thread_id == thread_id))
    cp = res.scalar_one_or_none()
    now = datetime.utcnow()
    if cp:
        cp.member_id = payload.member_id or cp.member_id
        cp.state_json = payload.state_json or {}
        cp.saga_status = payload.saga_status
        cp.active_node = payload.active_node
        cp.active_tier = payload.active_tier
        cp.updated_at = now
    else:
        cp = AgentCheckpoint(
            thread_id=thread_id,
            member_id=payload.member_id or "member-sanctuary",
            state_json=payload.state_json or {},
            saga_status=payload.saga_status,
            active_node=payload.active_node,
            active_tier=payload.active_tier,
            created_at=now,
            updated_at=now,
        )
        db.add(cp)
    await db.commit()
    return {
        "thread_id": cp.thread_id,
        "member_id": cp.member_id,
        "saga_status": cp.saga_status,
        "active_node": cp.active_node,
        "active_tier": cp.active_tier,
        "updated_at": cp.updated_at.isoformat(),
    }


@router.get("/checkpoints/{thread_id}")
async def get_agent_checkpoint(
    thread_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Loads a persisted LangGraph thread checkpoint from PostgreSQL for saga/session rehydration."""
    res = await db.execute(select(AgentCheckpoint).where(AgentCheckpoint.thread_id == thread_id))
    cp = res.scalar_one_or_none()
    if not cp:
        return {"found": False, "thread_id": thread_id, "state_json": None}
    return {
        "found": True,
        "thread_id": cp.thread_id,
        "member_id": cp.member_id,
        "state_json": cp.state_json,
        "saga_status": cp.saga_status,
        "active_node": cp.active_node,
        "active_tier": cp.active_tier,
        "updated_at": cp.updated_at.isoformat() if cp.updated_at else None,
    }
