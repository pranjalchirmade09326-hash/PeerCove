"""
PeerCove Multi-Agent Service Entrypoint (Port :8018).
Exposes HTTP, streaming, and voice endpoints for Next.js frontend consumption.
"""
import os
import sys
import asyncio
import logging
from pathlib import Path

# Add project root to sys.path
current_dir = Path(__file__).resolve().parent
agents_root = current_dir.parent
sys.path.insert(0, str(agents_root))

import json
import io
import time
import uuid
import base64
import wave
import struct
from collections import deque
from fastapi import FastAPI, HTTPException, Header, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse, PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional, Dict, Any, Tuple
from dotenv import load_dotenv

# Load environment variables from agents/.env
load_dotenv(agents_root / ".env")

from src.orchestrator import (
    orchestrator_app,
    build_initial_state,
    load_checkpoint_from_engine3,
    resume_listener_saga,
    route_next_node,
)
from src.nodes.voice_service import synthesize_speech, transcribe_audio
from src.nodes.llm_client import invoke_gemini_chat
from src.tools.mcp_client import (
    MindSpaceMCPClient,
    resolve_mcp_gateway_url,
    get_internal_service_headers,
)
from src.auth import (
    validate_token,
    validate_token_async,
    verify_token,
    AuthenticationError,
    _is_loopback_url,
    is_development_environment,
    verify_internal_service_key,
)
from src.observability.tracer import instrument_app
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST

logger = logging.getLogger("peercove.agents")

_PLACEHOLDER_MEMBER_IDS = {"", "member-user", "member-sanctuary"}


def _extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization or not authorization.strip():
        return None
    raw = authorization.strip()
    if raw.lower().startswith("bearer "):
        return raw[7:].strip() or ""
    return raw


async def _authenticate_and_resolve_member(
    authorization: Optional[str],
    requested_member_id: Optional[str] = None,
    x_internal_service_key: Optional[str] = None,
) -> Tuple[Optional[str], str]:
    token = _extract_bearer_token(authorization)
    is_internal_service = verify_internal_service_key(x_internal_service_key)
    jwt_member_id: Optional[str] = None

    if token is not None:
        is_valid, sub, _claims = await validate_token_async(token)
        if not is_valid:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired authentication token",
            )
        jwt_member_id = sub
    elif not is_development_environment() and not is_internal_service:
        raise HTTPException(
            status_code=401,
            detail="Authentication token required",
        )

    cleaned = (requested_member_id or "").strip()
    if jwt_member_id and not is_internal_service:
        is_dev_token = token is not None and (token == "dev-jwt-token" or token.startswith("dev-"))
        if cleaned and cleaned not in _PLACEHOLDER_MEMBER_IDS and cleaned != jwt_member_id:
            if not is_development_environment() or not is_dev_token:
                raise HTTPException(
                    status_code=403,
                    detail="member_id does not match authenticated subject",
                )
            resolved_member_id = cleaned
        else:
            resolved_member_id = jwt_member_id
    elif cleaned not in _PLACEHOLDER_MEMBER_IDS:
        resolved_member_id = cleaned
    else:
        resolved_member_id = jwt_member_id or "member-sanctuary"

    return token, resolved_member_id

app = FastAPI(
    title="PeerCove Multi-Agent Service",
    description="Engine 2: Multi-Agent Intelligence and Triage Service",
    version="2.2.0"
)
instrument_app(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ChatRequest(BaseModel):
    session_id: str
    member_id: str
    messages: List[Dict[str, Any]]
    active_tier: Optional[int] = 1

class IntakeRequest(BaseModel):
    message: str
    session_id: Optional[str] = None
    member_id: Optional[str] = "member-user"

class VoiceSynthesizeRequest(BaseModel):
    text: str
    target_language_code: Optional[str] = "hi-IN"
    speaker: Optional[str] = "priya"

@app.get("/")
def root():
    """Root endpoint for quick browser verification."""
    return {
        "service": "PeerCove Multi-Agent Engine",
        "status": "online",
        "port": 8018,
        "health": "/health",
        "docs": "/docs"
    }

@app.get("/health")
def health_check():
    """Service health verification endpoint."""
    return {
        "status": "healthy",
        "service": "PeerCove Multi-Agent Engine",
        "port": 8018,
        "framework": "LangGraph (StateGraph)"
    }

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """Silence browser favicon requests."""
    return Response(status_code=204)

@app.get("/metrics", include_in_schema=False)
def metrics_endpoint():
    """Prometheus metrics endpoint for Grafana / Telemetry scraping."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

class SagaResumeRequest(BaseModel):
    listener_id: str
    listener_name: str
    wait_duration_seconds: Optional[float] = 0.0

async def dispatch_safety_mcp_escalation(
    member_id: str,
    reason: str,
    source_channel: str,
    auth_token: Optional[str] = None,
    safety_case_id: Optional[str] = None,
) -> None:
    """Non-blocking Safety MCP escalation dispatched outside the <2ms Safety Sentinel hot path."""
    client = MindSpaceMCPClient(timeout_seconds=6.0, max_retries=1)
    safe_reason = (reason or "crisis_signal_detected")[:300]
    try:
        await client.call_core_mcp(
            "trigger_crisis_escalation",
            {
                "member_id": member_id or "member-sanctuary",
                "reason": safe_reason,
                "source_channel": source_channel,
                "safety_case_id": safety_case_id,
            },
            auth_token=auth_token,
        )
    except Exception as exc:
        logger.warning(f"[safety-mcp] trigger_crisis_escalation skipped/failed ({source_channel}): {exc}")

    try:
        await client.call_core_mcp(
            "create_safety_incident_case",
            {
                "member_id": member_id or "member-sanctuary",
                "case_id": safety_case_id,
                "source_channel": source_channel,
                "severity": "critical",
                "summary": safe_reason,
            },
            auth_token=auth_token,
        )
    except Exception as exc:
        logger.warning(f"[safety-mcp] create_safety_incident_case skipped/failed ({source_channel}): {exc}")

def resolve_executed_node(initial_state: Dict[str, Any], final_state: Dict[str, Any]) -> str:
    """Determines which of the 7 LangGraph nodes handled this execution turn."""
    if final_state.get("is_crisis"):
        return "safety_sentinel"
    explicit = final_state.get("active_node")
    if explicit and explicit != "safety_sentinel":
        return str(explicit)
    routed = route_next_node(initial_state)
    return "safety_sentinel" if routed == "__end__" else str(routed)


async def report_agent_execution(
    session_id: str,
    member_id: str,
    active_node: str,
    final_state: Dict[str, Any],
    source_channel: str = "intake_sse",
) -> None:
    """Non-blocking telemetry push to Engine 3 PostgreSQL & live SSE stream."""
    import httpx
    core_base = resolve_mcp_gateway_url().rstrip("/").rsplit("/mcp/call", 1)[0]
    orch_url = core_base + "/api/v1/orchestration/executions"
    internal_headers = get_internal_service_headers()
    payload = {
        "session_id": session_id,
        "member_id": member_id or "member-sanctuary",
        "active_node": active_node,
        "active_tier": int(final_state.get("active_tier", 1)),
        "triage_score": final_state.get("triage_score"),
        "is_crisis": bool(final_state.get("is_crisis", False)),
        "safety_case_id": final_state.get("safety_case_id"),
        "sentinel_latency_ms": final_state.get("sentinel_latency_ms"),
        "match_request_id": final_state.get("match_request_id"),
        "matched_listener_name": final_state.get("matched_listener_name"),
        "saga_status": final_state.get("saga_status"),
        "source_channel": source_channel,
    }
    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=not _is_loopback_url(orch_url)) as client:
            res_exec = await client.post(orch_url, json=payload, headers=internal_headers)
            if res_exec.status_code >= 400:
                logger.warning(f"[orchestration-telemetry] executions POST {res_exec.status_code}: {res_exec.text[:200]}")
            cp_url = core_base + f"/api/v1/orchestration/checkpoints/{session_id}"
            cp_state = {
                "session_id": session_id,
                "member_id": member_id or "member-sanctuary",
                "active_tier": int(final_state.get("active_tier", 1)),
                "triage_score": final_state.get("triage_score"),
                "is_crisis": bool(final_state.get("is_crisis", False)),
                "match_request_id": final_state.get("match_request_id"),
                "matched_listener_id": final_state.get("matched_listener_id"),
                "matched_listener_name": final_state.get("matched_listener_name"),
                "saga_status": final_state.get("saga_status"),
                "messages": list(final_state.get("messages", []))[-12:],
            }
            res_cp = await client.put(
                cp_url,
                headers=internal_headers,
                json={
                    "member_id": member_id or "member-sanctuary",
                    "state_json": cp_state,
                    "saga_status": final_state.get("saga_status"),
                    "active_node": active_node,
                    "active_tier": int(final_state.get("active_tier", 1)),
                },
            )
            if res_cp.status_code >= 400:
                logger.warning(f"[orchestration-telemetry] checkpoint PUT {res_cp.status_code}: {res_cp.text[:200]}")
    except Exception as exc:
        logger.warning(f"[orchestration-telemetry] skipped: {exc}")


@app.get("/api/v1/mcp/tools")
async def list_mcp_tools_proxy():
    """Lists all Engine 3 MCP Gateway tools visible to the multi-agent orchestrator."""
    tools = await MindSpaceMCPClient(timeout_seconds=2.5, max_retries=1).list_tools()
    return {"tools": tools, "count": len(tools)}

@app.post("/api/v1/sagas/{session_id}/resume")
async def resume_saga_endpoint(
    session_id: str,
    req: SagaResumeRequest,
    authorization: Optional[str] = Header(None),
    x_internal_service_key: Optional[str] = Header(None, alias="X-Internal-Service-Key"),
):
    """Rehydrates a suspended listener-matching saga checkpoint upon human acceptance."""
    await _authenticate_and_resolve_member(
        authorization, None, x_internal_service_key=x_internal_service_key
    )
    try:
        updated_state = await asyncio.to_thread(
            resume_listener_saga,
            session_id=session_id,
            listener_id=req.listener_id,
            listener_name=req.listener_name,
            wait_duration_seconds=req.wait_duration_seconds or 0.0,
        )
        asyncio.create_task(
            report_agent_execution(
                session_id=session_id,
                member_id=updated_state.get("member_id", "member-sanctuary"),
                active_node="peer_matcher",
                final_state=updated_state,
                source_channel="saga_resume",
            )
        )
        return {
            "session_id": session_id,
            "saga_status": updated_state.get("saga_status"),
            "matched_listener_id": updated_state.get("matched_listener_id"),
            "matched_listener_name": updated_state.get("matched_listener_name"),
        }
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.post("/api/v1/chat")
async def chat_endpoint(
    req: ChatRequest,
    authorization: Optional[str] = Header(None),
    x_internal_service_key: Optional[str] = Header(None, alias="X-Internal-Service-Key"),
):
    """Primary chat endpoint executing the LangGraph multi-agent cycle."""
    token, resolved_member_id = await _authenticate_and_resolve_member(
        authorization, req.member_id, x_internal_service_key=x_internal_service_key
    )

    initial_state = build_initial_state(
        session_id=req.session_id,
        member_id=resolved_member_id,
        messages=req.messages,
        auth_token=token,
        active_tier=req.active_tier or 1,
    )

    # Execute the Multi-Agent State Machine with session thread_id checkpointing
    final_state = await asyncio.to_thread(
        orchestrator_app.invoke,
        initial_state,
        {"configurable": {"thread_id": req.session_id}},
    )
    latest_reply = final_state["messages"][-1]
    is_crisis = bool(final_state.get("is_crisis", False))
    safety_case_id = final_state.get("safety_case_id")
    active_node = resolve_executed_node(initial_state, final_state)
    sentinel_latency_ms = final_state.get("sentinel_latency_ms")
    asyncio.create_task(
        report_agent_execution(
            session_id=req.session_id,
            member_id=resolved_member_id,
            active_node=active_node,
            final_state=final_state,
            source_channel="chat",
        )
    )
    if is_crisis:
        last_user_msg = next(
            (m.get("content", "") for m in reversed(req.messages) if m.get("role") == "user"),
            "",
        )
        asyncio.create_task(
            dispatch_safety_mcp_escalation(
                member_id=resolved_member_id,
                reason=last_user_msg,
                source_channel="chat",
                auth_token=token,
                safety_case_id=safety_case_id,
            )
        )

    return {
        "session_id": req.session_id,
        "reply": latest_reply,
        "active_node": active_node,
        "active_tier": int(final_state.get("active_tier", 1)),
        "sentinel_latency_ms": sentinel_latency_ms,
        "is_crisis": is_crisis,
        "safety_case_id": safety_case_id,
        "matched_listener": final_state.get("matched_listener_name"),
        "match_request_id": final_state.get("match_request_id"),
        "saga_status": final_state.get("saga_status"),
        "intent": final_state.get("intent", active_node),
        "guardrail_status": final_state.get("guardrail_status", "ok"),
        "user_state_bus": final_state.get("user_state_bus", {}),
        "a2ui_surface": final_state.get("a2ui_surface"),
    }

# Global in-memory multi-turn session cache
SESSION_MEMORIES: Dict[str, List[Dict[str, str]]] = {}

@app.post("/api/agent/intake")
async def intake_stream_endpoint(
    req: IntakeRequest,
    authorization: Optional[str] = Header(None),
    x_internal_service_key: Optional[str] = Header(None, alias="X-Internal-Service-Key"),
):
    """
    Direct endpoint for Next.js frontend proxy (INTAKE_AGENT_URL).
    Supports token streaming back to MemberDashboardView with full multi-turn conversational memory,
    emitting standards-compliant SSE (text_delta, agent_end, error) chunks matching parseChunkLine().
    """
    token, resolved_member_id = await _authenticate_and_resolve_member(
        authorization, req.member_id, x_internal_service_key=x_internal_service_key
    )
    sess_id = req.session_id or f"sess-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"

    # Retrieve or initialize conversation history for this session
    history = SESSION_MEMORIES.get(sess_id, [])
    history.append({"role": "user", "content": req.message})

    # If the LangGraph checkpointer already holds turns for this thread_id, pass only
    # the new user message because MindSpaceAgentState.messages uses operator.add.
    config = {"configurable": {"thread_id": sess_id}}
    existing_snapshot = await asyncio.to_thread(orchestrator_app.get_state, config)
    has_checkpoint = bool(existing_snapshot and existing_snapshot.values and existing_snapshot.values.get("messages"))
    if not has_checkpoint and req.session_id:
        restored_cp = await asyncio.to_thread(load_checkpoint_from_engine3, sess_id)
        if restored_cp and restored_cp.get("messages"):
            await asyncio.to_thread(orchestrator_app.update_state, config, restored_cp)
            has_checkpoint = True
    turn_messages = [{"role": "user", "content": req.message}] if has_checkpoint else list(history)

    initial_state = build_initial_state(
        session_id=sess_id,
        member_id=resolved_member_id,
        messages=turn_messages,
        auth_token=token,
    )

    try:
        # Offload synchronous LangGraph execution to worker thread with session checkpointing
        final_state = await asyncio.to_thread(
            orchestrator_app.invoke,
            initial_state,
            config,
        )
        latest_reply = final_state["messages"][-1]
        reply_content = latest_reply.get("content", "I am holding space for you.")
        is_crisis = bool(final_state.get("is_crisis", False))
        active_tier = int(final_state.get("active_tier", 1))
        saga_status = final_state.get("saga_status")
        match_request_id = final_state.get("match_request_id")
        matched_listener_name = final_state.get("matched_listener_name")
        safety_case_id = final_state.get("safety_case_id")
        triage_score = final_state.get("triage_score")
        active_node = resolve_executed_node(initial_state, final_state)
        sentinel_latency_ms = final_state.get("sentinel_latency_ms")
        a2ui_surface = final_state.get("a2ui_surface")
        asyncio.create_task(
            report_agent_execution(
                session_id=sess_id,
                member_id=resolved_member_id,
                active_node=active_node,
                final_state=final_state,
                source_channel="intake_sse",
            )
        )
        if is_crisis:
            asyncio.create_task(
                dispatch_safety_mcp_escalation(
                    member_id=resolved_member_id,
                    reason=req.message,
                    source_channel="intake_sse",
                    auth_token=token,
                    safety_case_id=safety_case_id,
                )
            )
    except Exception as e:
        logger.error(f"[intake_stream_endpoint] LangGraph orchestration error: {e}", exc_info=True)
        reply_content = "Thank you for sharing. I am here listening to you with empathy and care."
        is_crisis = False
        active_tier = 1
        saga_status = None
        match_request_id = None
        matched_listener_name = None
        safety_case_id = None
        triage_score = None
        active_node = "intake"
        sentinel_latency_ms = None
        a2ui_surface = None

    # Commit assistant response to session memory (bounded to 200 sessions)
    history.append({"role": "assistant", "content": reply_content})
    SESSION_MEMORIES[sess_id] = history[-20:]
    if len(SESSION_MEMORIES) > 200:
        oldest_key = next(iter(SESSION_MEMORIES))
        if oldest_key != sess_id:
            SESSION_MEMORIES.pop(oldest_key, None)

    async def sse_generator():
        try:
            words = reply_content.split(" ")
            for i, word in enumerate(words):
                token_text = word + (" " if i < len(words) - 1 else "")
                delta_payload = json.dumps({
                    "type": "text_delta",
                    "data": {"content": token_text}
                })
                yield f"data: {delta_payload}\n\n"
                await asyncio.sleep(0.004)

            if a2ui_surface:
                surface_payload = json.dumps({
                    "type": "a2ui_surface",
                    "surface": a2ui_surface,
                })
                yield f"data: {surface_payload}\n\n"

            end_payload = json.dumps({
                "type": "agent_end",
                "session_id": sess_id,
                "active_node": active_node,
                "sentinel_latency_ms": sentinel_latency_ms,
                "is_crisis": is_crisis,
                "active_tier": active_tier,
                "triage_score": triage_score,
                "safety_case_id": safety_case_id,
                "saga_status": saga_status,
                "match_request_id": match_request_id,
                "matched_listener_name": matched_listener_name,
                "a2ui_surface": a2ui_surface,
            })
            yield f"data: {end_payload}\n\n"
        except Exception as gen_err:
            logger.error(f"[intake_stream_endpoint] Generator streaming error: {gen_err}", exc_info=True)
            err_payload = json.dumps({
                "type": "error",
                "error": "A streaming interruption occurred."
            })
            yield f"data: {err_payload}\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "X-Session-Id": sess_id,
            "X-Is-Crisis": str(is_crisis).lower(),
            "X-Active-Tier": str(active_tier),
            "Cache-Control": "no-cache",
            "Connection": "keep-alive"
        }
    )

@app.post("/api/v1/voice/synthesize")
async def voice_synthesize_endpoint(req: VoiceSynthesizeRequest):
    """Synthesizes text into natural audio using Sarvam TTS."""
    result = await synthesize_speech(
        text=req.text,
        target_language_code=req.target_language_code or "hi-IN",
        speaker=req.speaker or "priya"
    )
    return result

@app.post("/api/v1/voice/transcribe")
async def voice_transcribe_endpoint(
    request: Request,
    authorization: Optional[str] = Header(None),
    x_internal_service_key: Optional[str] = Header(None, alias="X-Internal-Service-Key"),
):
    """
    Transcribes user spoken voice audio into text using Sarvam STT with Google Gemini multimodal fallback.
    Accepts both multipart/form-data and raw binary audio bodies with arbitrary audio/webm, audio/wav, or audio/ogg MIME types.
    """
    await _authenticate_and_resolve_member(
        authorization, None, x_internal_service_key=x_internal_service_key
    )

    content_type = request.headers.get("content-type", "")
    audio_bytes = b""
    mime_type = "audio/webm"

    if "multipart/form-data" in content_type:
        form = await request.form()
        uploaded_file = form.get("file") or form.get("audio")
        if uploaded_file and hasattr(uploaded_file, "read"):
            audio_bytes = await uploaded_file.read()
            mime_type = getattr(uploaded_file, "content_type", "audio/webm") or "audio/webm"
    else:
        audio_bytes = await request.body()
        if content_type:
            mime_type = content_type.split(";")[0].strip()

    if not audio_bytes:
        return {"status": "empty", "transcript": ""}

    result = await transcribe_audio(audio_bytes, mime_type=mime_type)
    return result

def pcm16_to_wav(pcm_bytes: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Wraps raw 16-bit PCM audio frames into valid WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()

def calculate_energy(pcm_chunk: bytes) -> float:
    """Computes average absolute amplitude of PCM-16 chunk."""
    if not pcm_chunk:
        return 0.0
    count = len(pcm_chunk) // 2
    if count == 0:
        return 0.0
    samples = struct.unpack(f"{count}h", pcm_chunk[:count*2])
    return sum(abs(s) for s in samples) / count

@app.websocket("/ws/audio")
@app.websocket("/audio")
async def voice_websocket_endpoint(websocket: WebSocket):
    """
    Real-time bidirectional WebSocket voice streaming endpoint.
    Communicates directly with VoiceIntakeTest and frontend voice components.
    Features:
      - Authenticated connection with cryptographic EdDSA JWT validation & session isolation.
      - Integrated LangGraph orchestration executing Safety Sentinel before generation.
      - Adaptive Voice Activity Detection (VAD) with pre-speech roll buffer.
      - Automatic language detection (Hindi, Hinglish, English) via Sarvam STT (saaras:v3).
      - Multi-turn conversational memory with non-blocking async execution.
      - Crisis voice response synthesis with Tele-MANAS (14416) emergency audio.
    """
    # 1. Authenticate WebSocket connection
    token = websocket.query_params.get("token") or _extract_bearer_token(
        websocket.headers.get("authorization")
    )
    is_valid, member_id, claims = await validate_token_async(token)
    if not is_valid:
        logger.warning("[ws/audio] Unauthorized connection attempt rejected (missing or invalid token)")
        await websocket.accept()
        await websocket.send_json({
            "type": "error",
            "code": 4401,
            "detail": "Unauthorized: Valid authentication token required",
        })
        await websocket.close(code=4401, reason="Unauthorized: Valid authentication token required")
        return

    await websocket.accept()
    sess_id = f"voice-sess-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
    ws_config = {"configurable": {"thread_id": sess_id}}
    session_history: List[Dict[str, str]] = []

    # 2. Send greeting phase
    await websocket.send_json({"type": "status", "status": "greeting"})
    greeting_text = "Namaste. I am your PeerCove Voice Companion. I am here listening to you with care. How are you feeling today?"
    session_history.append({"role": "assistant", "content": greeting_text})

    greeting_voice = await synthesize_speech(greeting_text)
    greeting_b64 = greeting_voice.get("audio_base64")
    
    await websocket.send_json({
        "type": "text",
        "text": greeting_text,
        "audio": greeting_b64
    })
    await websocket.send_json({"type": "status", "status": "ready"})

    # Natural conversational cooldown (allows natural barge-in / speech)
    greeting_bytes_len = (len(greeting_b64) * 3 // 4 - 44) if greeting_b64 else 0
    greeting_duration = max(1.5, min(4.0, greeting_bytes_len / 48000.0)) if greeting_bytes_len > 0 else 2.0
    ai_speaking_until = asyncio.get_event_loop().time() + greeting_duration

    audio_buffer = bytearray()
    pre_speech_ring = deque(maxlen=30)  # ~300ms pre-roll to preserve starting syllables
    silence_frames = 0
    speech_confirm_frames = 0
    speech_detected = False
    ambient_noise = 80.0
    last_text_turn_at = 0.0

    # Common single-syllable acoustic noise / false triggers to ignore
    NOISE_TOKENS = {"कि", "वाह", "आ", "जी", "हां", "हाँ", "uh", "um", "ah", "oh"}

    try:
        while True:
            message = await websocket.receive()
            now_ts = asyncio.get_event_loop().time()
            if "bytes" in message and message["bytes"]:
                # Suppress echo pickup while AI TTS is speaking or right after a text frame turn
                if now_ts < ai_speaking_until or (now_ts - last_text_turn_at) < 2.5:
                    audio_buffer.clear()
                    pre_speech_ring.clear()
                    speech_detected = False
                    speech_confirm_frames = 0
                    silence_frames = 0
                    continue

                chunk = message["bytes"]
                energy = calculate_energy(chunk)

                # Dynamic background noise floor estimation
                if not speech_detected:
                    ambient_noise = 0.95 * ambient_noise + 0.05 * energy
                    pre_speech_ring.append(chunk)

                # Robust threshold: speech is significantly above ambient floor
                speech_threshold = max(280.0, ambient_noise * 1.85)

                if energy > speech_threshold:
                    speech_confirm_frames += 1
                    if speech_confirm_frames >= 5:  # ~50ms sustained sound confirms speech
                        if not speech_detected:
                            speech_detected = True
                            silence_frames = 0
                            for pre_chunk in pre_speech_ring:
                                audio_buffer.extend(pre_chunk)
                            pre_speech_ring.clear()
                        audio_buffer.extend(chunk)
                        silence_frames = 0
                elif speech_detected:
                    audio_buffer.extend(chunk)
                    silence_frames += 1
                    speech_confirm_frames = max(0, speech_confirm_frames - 1)
                else:
                    speech_confirm_frames = max(0, speech_confirm_frames - 1)

                # Turn-End detection:
                # Requires at least ~0.75s (24,000 bytes) of actual speech and a natural pause (~0.85s, 80 frames)
                should_process = False
                if speech_detected and silence_frames >= 75 and len(audio_buffer) >= 24000:
                    should_process = True
                elif len(audio_buffer) >= 384000:  # Safety cap at ~12 seconds
                    should_process = True

                if should_process:
                    wav_data = pcm16_to_wav(bytes(audio_buffer), sample_rate=16000, channels=1)
                    audio_buffer.clear()
                    pre_speech_ring.clear()
                    speech_detected = False
                    speech_confirm_frames = 0
                    silence_frames = 0

                    # Transcribe user speech via Sarvam STT with auto-detect (Hindi, Hinglish, English) and Gemini fallback
                    stt_result = await transcribe_audio(wav_data, mime_type="audio/wav", language_code="unknown")
                    transcript = stt_result.get("transcript", "").strip()
                    logger.info(f"[ws/audio] Captured user speech: '{transcript}'")

                    # Valid speech check: ignore empty, single punctuation, or isolated noise words
                    clean_words = [w for w in transcript.split() if w not in NOISE_TOKENS]
                    if transcript and len(transcript) >= 3 and len(clean_words) >= 1:
                        await websocket.send_json({"type": "transcript", "text": transcript})
                        await websocket.send_json({"type": "status", "status": "thinking"})

                        # Construct MindSpaceAgentState without duplicating checkpointed history
                        existing_snapshot = await asyncio.to_thread(orchestrator_app.get_state, ws_config)
                        has_checkpoint = bool(
                            existing_snapshot
                            and existing_snapshot.values
                            and existing_snapshot.values.get("messages")
                        )
                        turn_messages = (
                            [{"role": "user", "content": transcript}]
                            if has_checkpoint
                            else list(session_history) + [{"role": "user", "content": transcript}]
                        )
                        initial_state = build_initial_state(
                            session_id=sess_id,
                            member_id=member_id or "member-sanctuary",
                            messages=turn_messages,
                            auth_token=token,
                        )

                        final_state: Optional[Dict[str, Any]] = None
                        try:
                            # Execute LangGraph asynchronously via worker thread with session thread_id
                            final_state = await asyncio.to_thread(
                                orchestrator_app.invoke,
                                initial_state,
                                ws_config,
                            )
                            latest_reply = final_state["messages"][-1]
                            reply = latest_reply.get("content", "I am holding space for you.")
                            is_crisis = bool(final_state.get("is_crisis", False))
                        except Exception as e:
                            logger.error(f"[ws/audio] LangGraph execution error: {e}", exc_info=True)
                            final_state = None
                            reply = "Thank you for sharing. I am here listening to you with empathy and care."
                            is_crisis = False

                        session_history.append({"role": "user", "content": transcript})
                        session_history.append({"role": "assistant", "content": reply})

                        safety_case_id = (
                            final_state.get("safety_case_id") if isinstance(final_state, dict) else None
                        )
                        active_tier = (
                            int(final_state.get("active_tier", 1))
                            if isinstance(final_state, dict)
                            else 1
                        )

                        # Spoken guidance synthesis (TTS)
                        spoken_text = reply
                        if isinstance(final_state, dict):
                            asyncio.create_task(
                                report_agent_execution(
                                    session_id=sess_id,
                                    member_id=member_id or "member-sanctuary",
                                    active_node=resolve_executed_node(initial_state, final_state),
                                    final_state=final_state,
                                    source_channel="voice_ws",
                                )
                            )
                        if is_crisis:
                            asyncio.create_task(
                                dispatch_safety_mcp_escalation(
                                    member_id=member_id or "member-sanctuary",
                                    reason=transcript,
                                    source_channel="voice_ws",
                                    auth_token=token,
                                    safety_case_id=safety_case_id,
                                )
                            )
                            spoken_text = (
                                "Please know that immediate support is available. "
                                "You can call Tele-MANAS at 14416 or dial emergency at 112. "
                                "We are here with you."
                            )

                        # Synthesize speech via Sarvam TTS (bulbul:v3 @ 24kHz)
                        tts_result = await synthesize_speech(spoken_text)
                        audio_b64 = tts_result.get("audio_base64")

                        # Cooldown calculation
                        if audio_b64:
                            audio_raw_len = len(audio_b64) * 3 // 4 - 44
                            audio_duration = max(2.0, min(6.0, audio_raw_len / 48000.0))
                        else:
                            audio_duration = max(2.0, min(5.0, len(reply.split()) * 0.35))

                        ai_speaking_until = asyncio.get_event_loop().time() + audio_duration

                        await websocket.send_json({
                            "type": "text",
                            "text": reply,
                            "audio": audio_b64,
                            "is_crisis": is_crisis,
                            "safety_case_id": safety_case_id,
                            "active_tier": active_tier,
                        })
                        await websocket.send_json({"type": "status", "status": "ready"})
            elif "text" in message and message["text"]:
                try:
                    data = json.loads(message["text"])
                    user_text = data.get("text") or data.get("message")
                    if user_text:
                        last_text_turn_at = asyncio.get_event_loop().time()
                        audio_buffer.clear()
                        pre_speech_ring.clear()
                        speech_detected = False
                        speech_confirm_frames = 0
                        silence_frames = 0
                        await websocket.send_json({"type": "transcript", "text": user_text})
                        await websocket.send_json({"type": "status", "status": "thinking"})

                        existing_snapshot = await asyncio.to_thread(orchestrator_app.get_state, ws_config)
                        has_checkpoint = bool(
                            existing_snapshot
                            and existing_snapshot.values
                            and existing_snapshot.values.get("messages")
                        )
                        turn_messages = (
                            [{"role": "user", "content": user_text}]
                            if has_checkpoint
                            else list(session_history) + [{"role": "user", "content": user_text}]
                        )
                        initial_state = build_initial_state(
                            session_id=sess_id,
                            member_id=member_id or "member-sanctuary",
                            messages=turn_messages,
                            auth_token=token,
                        )

                        final_state: Optional[Dict[str, Any]] = None
                        try:
                            final_state = await asyncio.to_thread(
                                orchestrator_app.invoke,
                                initial_state,
                                ws_config,
                            )
                            latest_reply = final_state["messages"][-1]
                            reply = latest_reply.get("content", "I am holding space for you.")
                            is_crisis = bool(final_state.get("is_crisis", False))
                        except Exception as e:
                            logger.error(f"[ws/audio] Text frame LangGraph error: {e}", exc_info=True)
                            final_state = None
                            reply = "Thank you for sharing. I am here listening to you with empathy and care."
                            is_crisis = False

                        session_history.append({"role": "user", "content": user_text})
                        session_history.append({"role": "assistant", "content": reply})

                        safety_case_id = (
                            final_state.get("safety_case_id") if isinstance(final_state, dict) else None
                        )
                        active_tier = (
                            int(final_state.get("active_tier", 1))
                            if isinstance(final_state, dict)
                            else 1
                        )

                        spoken_text = reply
                        if isinstance(final_state, dict):
                            asyncio.create_task(
                                report_agent_execution(
                                    session_id=sess_id,
                                    member_id=member_id or "member-sanctuary",
                                    active_node=resolve_executed_node(initial_state, final_state),
                                    final_state=final_state,
                                    source_channel="voice_ws_text",
                                )
                            )
                        if is_crisis:
                            asyncio.create_task(
                                dispatch_safety_mcp_escalation(
                                    member_id=member_id or "member-sanctuary",
                                    reason=user_text,
                                    source_channel="voice_ws_text",
                                    auth_token=token,
                                    safety_case_id=safety_case_id,
                                )
                            )
                            spoken_text = (
                                "Please know that immediate support is available. "
                                "You can reach Tele-MANAS at 14416 or call emergency services at 112. "
                                "We are here with you."
                            )

                        tts_result = await synthesize_speech(spoken_text)
                        audio_b64 = tts_result.get("audio_base64")
                        if audio_b64:
                            audio_raw_len = len(audio_b64) * 3 // 4 - 44
                            audio_duration = max(2.0, min(6.0, audio_raw_len / 48000.0))
                        else:
                            audio_duration = max(2.0, min(5.0, len(reply.split()) * 0.35))
                        ai_speaking_until = asyncio.get_event_loop().time() + audio_duration

                        await websocket.send_json({
                            "type": "text",
                            "text": reply,
                            "audio": audio_b64,
                            "is_crisis": is_crisis,
                            "safety_case_id": safety_case_id,
                            "active_tier": active_tier,
                        })
                        await websocket.send_json({"type": "status", "status": "ready"})
                except Exception as e:
                    logger.error(f"[ws/audio] Text frame handling error: {e}", exc_info=True)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"[ws/audio] connection closed: {e}")

def main():
    import uvicorn
    port = int(os.getenv("PORT", 8018))
    uvicorn.run("src.main:app", host="0.0.0.0", port=port, reload=True)

if __name__ == "__main__":
    main()
