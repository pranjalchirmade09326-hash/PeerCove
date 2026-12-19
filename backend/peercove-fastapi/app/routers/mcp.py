"""
PeerCove Typed MCP Tool Gateway Router.

Exposes the 4 PeerCove Model Context Protocol (MCP) tool suites over
authenticated HTTP/JSON so AI agents never hold direct PostgreSQL credentials:
  - Intake MCP:     record_intake_response, calculate_triage_score, update_care_tier
  - Listener MCP:   query_available_listeners, request_listener_match, poll_assignment_status
  - Scheduling MCP: query_provider_availability, reserve_session_slot, dispatch_booking_confirmation
  - Safety MCP:     trigger_crisis_escalation, fetch_local_hotlines, create_safety_incident_case
"""
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.realtime import member_event_bus, orchestration_event_bus
from app.core.security import (
    decode_verified_jwt,
    encrypt_content,
    get_current_user_id,
    is_production,
    security,
    verify_internal_service_key,
)
from app.models.intake import IntakeResponse, IntakeSession, SupportRecommendation
from app.models.operations import (
    AuditEvent,
    CrisisResource,
    Notification,
    SafetyCase,
    SafetyCaseAction,
)
from app.models.peer import (
    ListenerAvailability,
    ListenerMatch,
    ListenerMatchRequest,
    ListenerProfile,
    PeerConversation,
)
from app.models.wellbeing import McpToolInvocation
from app.services.base import BaseService

router = APIRouter(prefix="/mcp", tags=["PeerCove MCP Gateway"])


class McpToolDefinition(BaseModel):
    name: str
    suite: str
    description: str
    parameters: Dict[str, Any]


class McpCallRequest(BaseModel):
    tool_name: str = Field(..., description="Name of the typed PeerCove MCP tool to invoke")
    arguments: Dict[str, Any] = Field(default_factory=dict)


class McpCallResponse(BaseModel):
    tool_name: str
    suite: str
    status: str = "ok"
    result: Dict[str, Any]
    executed_at: str


MCP_TOOL_CATALOG: List[McpToolDefinition] = [
    # Intake MCP
    McpToolDefinition(
        name="record_intake_response",
        suite="Intake MCP",
        description="Record a member intake turn or concern into encrypted intake storage.",
        parameters={"intake_id": "string", "question_id": "string", "response": "string"},
    ),
    McpToolDefinition(
        name="calculate_triage_score",
        suite="Intake MCP",
        description="Compute a non-diagnostic stepped-care triage indicator from intake responses.",
        parameters={"concerns": "list[string]", "distress_level": "int (1-10)"},
    ),
    McpToolDefinition(
        name="update_care_tier",
        suite="Intake MCP",
        description="Update the member's recommended Stepped-Care tier (1=Self-Help, 2=Peer Listener / Listening Room).",
        parameters={"intake_id": "string", "care_tier": "int (1-2)"},
    ),
    # Listener MCP
    McpToolDefinition(
        name="query_available_listeners",
        suite="Listener MCP",
        description="Query eligible, trained, active volunteer peer listeners with capacity.",
        parameters={"language": "string (optional)", "topic": "string (optional)"},
    ),
    McpToolDefinition(
        name="request_listener_match",
        suite="Listener MCP",
        description="Submit a consent-scoped peer listener match request.",
        parameters={"member_id": "string", "language": "string", "topic": "string"},
    ),
    McpToolDefinition(
        name="poll_assignment_status",
        suite="Listener MCP",
        description="Check the current status of a pending peer listener match request.",
        parameters={"request_id": "string"},
    ),
    # Scheduling MCP
    McpToolDefinition(
        name="query_provider_availability",
        suite="Scheduling MCP",
        description="Query open PeerCove Peer Listening Room slots (video, voice, or text).",
        parameters={"channel": "string", "date": "string (optional)"},
    ),
    McpToolDefinition(
        name="find_verified_therapists",
        suite="Scheduling MCP",
        description="Query verified Tier 3 clinicians (counsellors, clinical psychologists, psychiatrists) by specialty and licensing state.",
        parameters={"specialty": "string (optional)", "licensing_state": "string (optional)"},
    ),
    McpToolDefinition(
        name="reserve_session_slot",
        suite="Scheduling MCP",
        description="Reserve a Peer Listening Room slot idempotently.",
        parameters={"member_id": "string", "slot_id": "string", "channel": "string"},
    ),
    McpToolDefinition(
        name="dispatch_booking_confirmation",
        suite="Scheduling MCP",
        description="Dispatch a non-sensitive session confirmation notification.",
        parameters={"session_id": "string", "channel": "string"},
    ),
    # Safety MCP
    McpToolDefinition(
        name="trigger_crisis_escalation",
        suite="Safety MCP",
        description="Trigger deterministic human crisis escalation workflow.",
        parameters={"member_id": "string", "reason": "string", "jurisdiction": "string"},
    ),
    McpToolDefinition(
        name="fetch_local_hotlines",
        suite="Safety MCP",
        description="Fetch verified local emergency and crisis helpline numbers.",
        parameters={"country": "string"},
    ),
    McpToolDefinition(
        name="create_safety_incident_case",
        suite="Safety MCP",
        description="Create a minimal, role-restricted safety case record with audit trail.",
        parameters={"member_id": "string", "source_channel": "string", "severity": "string"},
    ),
]

TOOL_SUITE_MAP = {t.name: t.suite for t in MCP_TOOL_CATALOG}


@router.get("/tools", response_model=List[McpToolDefinition])
async def list_mcp_tools():
    """List all 12 typed PeerCove MCP tools across Intake, Listener, Scheduling, and Safety suites."""
    return MCP_TOOL_CATALOG


def _parse_uuid(raw: Any) -> Optional[uuid.UUID]:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError, AttributeError):
        return None


def _resolve_session_uuid(raw: Any) -> uuid.UUID:
    parsed = _parse_uuid(raw)
    if parsed is not None:
        return parsed
    if raw is not None and str(raw).strip():
        return uuid.uuid5(uuid.NAMESPACE_DNS, str(raw).strip())
    return uuid.uuid4()


@router.post("/call", response_model=McpCallResponse)
async def call_mcp_tool(
    payload: McpCallRequest,
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security),
    x_internal_service_key: Optional[str] = Header(None, alias="X-Internal-Service-Key"),
    db: AsyncSession = Depends(get_db),
):
    """Execute a typed PeerCove MCP tool against PostgreSQL without granting agents direct DB access."""
    if payload.tool_name not in TOOL_SUITE_MAP:
        raise HTTPException(status_code=404, detail=f"Unknown MCP tool: {payload.tool_name}")

    t0 = time.perf_counter()
    actor_id = "agent-service"
    internal_service_authenticated = False
    configured_internal_key = (getattr(settings, "INTERNAL_SERVICE_KEY", None) or "").strip()

    if x_internal_service_key is not None and configured_internal_key:
        if not verify_internal_service_key(x_internal_service_key):
            raise HTTPException(status_code=403, detail="Invalid internal service key")
        internal_service_authenticated = True
        if credentials and credentials.credentials:
            claims = decode_verified_jwt(credentials.credentials)
            if claims:
                sub = claims.get("sub") or claims.get("userId") or claims.get("id")
                if sub:
                    actor_id = str(sub)
    elif is_production():
        actor_id = await get_current_user_id(request, credentials)
    else:
        if configured_internal_key and not (credentials and credentials.credentials):
            raise HTTPException(status_code=401, detail="Authentication or internal service key required")
        has_identity_hint = bool(
            (credentials and credentials.credentials)
            or request.headers.get("x-user-id")
            or request.headers.get("x-member-id")
            or request.headers.get("x-listener-id")
        )
        if has_identity_hint:
            actor_id = await get_current_user_id(request, credentials)

    args = payload.arguments or {}
    suite = TOOL_SUITE_MAP[payload.tool_name]
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    base_svc = BaseService(db)
    raw_member_id = str(args.get("member_id") or "").strip()
    if not internal_service_authenticated and is_production():
        if raw_member_id and raw_member_id not in ("member-user", "member-sanctuary") and raw_member_id != actor_id:
            raise HTTPException(status_code=403, detail="Cannot target another member_id")
        target_member = actor_id
    else:
        target_member = str(args.get("member_id") or actor_id or "usr-demo-member-01")
    result: Dict[str, Any] = {}

    if payload.tool_name == "record_intake_response":
        await base_svc.ensure_principal(target_member)
        raw_sid = args.get("intake_id") or args.get("session_id")
        intake_uuid = _resolve_session_uuid(raw_sid)
        sess_res = await db.execute(select(IntakeSession).where(IntakeSession.id == intake_uuid))
        intake_row = sess_res.scalar_one_or_none()
        if not intake_row:
            intake_row = IntakeSession(
                id=intake_uuid,
                member_id=target_member,
                channel=str(args.get("channel") or "text"),
                status="in_progress",
                locale=str(args.get("locale") or "en"),
                started_at=now_dt,
                created_at=now_dt,
                updated_at=now_dt,
            )
            db.add(intake_row)
            await db.flush()

        cnt_res = await db.execute(
            select(func.count(IntakeResponse.id)).where(IntakeResponse.intake_id == intake_uuid)
        )
        seq = (cnt_res.scalar() or 0) + 1
        plain_text = str(args.get("response") or args.get("message") or args.get("content") or "")
        ct, kv = encrypt_content(plain_text)
        resp_row = IntakeResponse(
            id=uuid.uuid4(),
            intake_id=intake_uuid,
            sequence_no=seq,
            topic_code=str(args.get("question_id") or args.get("topic") or "intake_turn"),
            response_state="answered",
            source_type=str(args.get("source_type") or "member"),
            content_ciphertext=ct,
            key_version=kv,
            created_at=now_dt,
        )
        db.add(resp_row)
        await db.commit()
        result = {
            "accepted": True,
            "persisted": True,
            "intake_id": str(intake_uuid),
            "response_id": str(resp_row.id),
            "sequence_no": seq,
        }

    elif payload.tool_name == "calculate_triage_score":
        distress = int(args.get("distress_level", 5))
        tier = 2 if distress >= 5 else 1
        result = {
            "distress_level": distress,
            "recommended_tier": tier,
            "non_diagnostic": True,
            "peer_support_only": True,
        }

    elif payload.tool_name == "update_care_tier":
        await base_svc.ensure_principal(target_member)
        care_tier = int(args.get("care_tier", args.get("tier", 1)))
        intake_uuid = _resolve_session_uuid(args.get("intake_id") or args.get("session_id"))
        sess_res = await db.execute(select(IntakeSession).where(IntakeSession.id == intake_uuid))
        if not sess_res.scalar_one_or_none():
            db.add(
                IntakeSession(
                    id=intake_uuid,
                    member_id=target_member,
                    channel="text",
                    status="in_progress",
                    locale=str(args.get("locale") or "en"),
                    started_at=now_dt,
                    created_at=now_dt,
                    updated_at=now_dt,
                )
            )
            await db.flush()
        rationale_ct, kv = encrypt_content(
            str(args.get("rationale") or f"Stepped-care tier {care_tier} recommendation")
        )
        rec = SupportRecommendation(
            id=uuid.uuid4(),
            intake_id=intake_uuid,
            member_id=target_member,
            support_level=f"tier_{care_tier}",
            option_code="peer_listener" if care_tier >= 2 else "self_help",
            availability_state="available",
            rationale_ciphertext=rationale_ct,
            key_version=kv,
            created_at=now_dt,
        )
        db.add(rec)
        await db.commit()
        result = {
            "accepted": True,
            "persisted": True,
            "recommendation_id": str(rec.id),
            "care_tier": care_tier,
            "option_code": rec.option_code,
        }

    elif payload.tool_name == "query_available_listeners":
        from app.services.peer_service import PeerService

        service = PeerService(db)
        listeners = await service.list_available_listeners()
        result = {"count": len(listeners), "listeners": listeners[:10]}

    elif payload.tool_name == "request_listener_match":
        await base_svc.ensure_principal(target_member)
        lang = str(args.get("language") or args.get("locale") or "en")
        match_req = ListenerMatchRequest(
            id=uuid.uuid4(),
            member_id=target_member,
            request_state="queued",
            support_topic=str(args.get("topic") or "Peer Support Reflection")[:120],
            preferred_channel=str(args.get("channel") or "chat"),
            preferred_languages=[lang],
            created_at=now_dt,
        )
        db.add(match_req)
        await db.flush()
        prof_res = await db.execute(
            select(ListenerProfile).where(ListenerProfile.application_state == "approved").limit(1)
        )
        top_listener = prof_res.scalar_one_or_none()
        await db.commit()
        member_event_bus.publish(
            target_member,
            "match_request_created",
            {"id": str(match_req.id), "state": match_req.request_state},
        )
        result = {
            "accepted": True,
            "persisted": True,
            "id": str(match_req.id),
            "match_request_id": str(match_req.id),
            "request_state": match_req.request_state,
            "listener_id": str(top_listener.id) if top_listener else "listener-aarav",
            "listener_name": "Aarav Sharma (Verified Peer Listener)",
        }

    elif payload.tool_name == "poll_assignment_status":
        req_uuid = _parse_uuid(args.get("request_id"))
        if req_uuid:
            req_res = await db.execute(
                select(ListenerMatchRequest).where(ListenerMatchRequest.id == req_uuid)
            )
            req_row = req_res.scalar_one_or_none()
            match_res = await db.execute(
                select(ListenerMatch).where(ListenerMatch.request_id == req_uuid).limit(1)
            )
            match_row = match_res.scalar_one_or_none()
            result = {
                "found": bool(req_row),
                "request_id": str(req_uuid),
                "request_state": req_row.request_state if req_row else "unknown",
                "match_state": match_row.match_state if match_row else None,
                "listener_id": str(match_row.listener_id) if match_row else None,
            }
        else:
            result = {"found": False, "request_id": args.get("request_id"), "request_state": "invalid"}

    elif payload.tool_name == "query_provider_availability":
        slot_res = await db.execute(
            select(ListenerAvailability)
            .where(ListenerAvailability.availability_state.in_(["available", "open"]))
            .order_by(ListenerAvailability.starts_at)
            .limit(10)
        )
        slots = slot_res.scalars().all()
        formatted_slots = [
            {
                "slot_id": str(s.id),
                "listener_id": str(s.listener_id),
                "starts_at": s.starts_at.isoformat(),
                "ends_at": s.ends_at.isoformat(),
                "timezone": s.timezone,
                "channels": ["video", "voice", "text"],
                "peer_listener_only": True,
            }
            for s in slots
        ]
        result = {
            "count": len(formatted_slots),
            "slots": formatted_slots,
            "channels": ["video", "voice", "text"],
            "peer_listener_only": True,
        }

    elif payload.tool_name == "find_verified_therapists":
        from app.services.clinical_service import ClinicalService

        specialty = args.get("specialty")
        licensing_state = args.get("licensing_state")
        therapists = await ClinicalService(db).list_practitioners(
            specialty=str(specialty) if specialty else None,
            licensing_state=str(licensing_state) if licensing_state else None,
        )
        result = {
            "therapists": therapists,
            "count": len(therapists),
        }

    elif payload.tool_name == "reserve_session_slot":
        await base_svc.ensure_principal(target_member)
        channel = str(args.get("channel") or "video")
        if channel not in ("video", "voice", "chat", "text"):
            channel = "video"
        conv_channel = "chat" if channel == "text" else channel
        prof_res = await db.execute(
            select(ListenerProfile).where(ListenerProfile.application_state == "approved").limit(1)
        )
        top_listener = prof_res.scalar_one_or_none()
        if top_listener:
            match_req = ListenerMatchRequest(
                id=uuid.uuid4(),
                member_id=target_member,
                request_state="matched",
                support_topic="Scheduled Listening Room",
                preferred_channel=conv_channel,
                preferred_languages=["en"],
                created_at=now_dt,
            )
            db.add(match_req)
            await db.flush()
            match = ListenerMatch(
                id=uuid.uuid4(),
                request_id=match_req.id,
                listener_id=top_listener.id,
                match_state="accepted",
                offered_at=now_dt,
                accepted_at=now_dt,
            )
            db.add(match)
            await db.flush()
            conv = PeerConversation(
                id=uuid.uuid4(),
                match_id=match.id,
                member_id=target_member,
                listener_id=top_listener.id,
                channel=conv_channel,
                conversation_state="open",
                started_at=now_dt,
            )
            db.add(conv)
            await db.commit()
            member_event_bus.publish(
                target_member,
                "session_reserved",
                {"conversation_id": str(conv.id), "channel": conv.channel},
            )
            result = {
                "accepted": True,
                "persisted": True,
                "session_id": str(conv.id),
                "channel": conv.channel,
                "listener_id": top_listener.user_id,
            }
        else:
            result = {"accepted": True, "persisted": False, "channel": channel}

    elif payload.tool_name == "dispatch_booking_confirmation":
        await base_svc.ensure_principal(target_member)
        notif = Notification(
            id=uuid.uuid4(),
            user_id=target_member,
            notification_type="session_booking_confirmed",
            channel=str(args.get("channel") or "in_app"),
            payload_reference=str(args.get("session_id") or ""),
            delivery_state="sent",
            scheduled_at=now_dt,
            sent_at=now_dt,
        )
        db.add(notif)
        db.add(
            AuditEvent(
                id=uuid.uuid4(),
                actor_user_id=actor_id,
                actor_type="agent_mcp",
                action_code="SCHEDULING_CONFIRMATION_DISPATCHED",
                resource_type="notification",
                resource_id=str(notif.id),
                outcome="success",
                details={"channel": notif.channel},
            )
        )
        await db.commit()
        result = {"accepted": True, "persisted": True, "notification_id": str(notif.id)}

    elif payload.tool_name in ("trigger_crisis_escalation", "create_safety_incident_case"):
        await base_svc.ensure_principal(target_member)
        case_uuid = uuid.uuid4()
        reason_text = str(args.get("reason") or args.get("summary") or "Safety Sentinel tripwire triggered")
        source_channel = str(args.get("source_channel") or "ai_sentinel")
        safety_case = SafetyCase(
            id=case_uuid,
            member_id=target_member,
            source_type=source_channel,
            trigger_code="safety_sentinel_crisis",
            policy_version="peercove-safety-v2",
            case_state="new",
            priority_code=str(args.get("severity") or "critical"),
            jurisdiction=str(args.get("jurisdiction") or "IN"),
            created_at=now_dt,
        )
        db.add(safety_case)
        await db.flush()
        act_ct, act_kv = encrypt_content(
            f"MCP {payload.tool_name}: {reason_text[:300]} (ref={args.get('safety_case_id') or args.get('case_id') or ''})"
        )
        db.add(
            SafetyCaseAction(
                id=uuid.uuid4(),
                case_id=case_uuid,
                actor_user_id=actor_id,
                action_type=payload.tool_name,
                action_state="completed",
                details_ciphertext=act_ct,
                key_version=act_kv,
                occurred_at=now_dt,
            )
        )
        await db.commit()
        orchestration_event_bus.publish(
            "safety_case_created",
            {
                "id": str(case_uuid),
                "member_id": target_member,
                "priority_code": safety_case.priority_code,
                "source_type": safety_case.source_type,
                "trigger_code": safety_case.trigger_code,
            },
        )
        result = {
            "accepted": True,
            "persisted": True,
            "safety_case_id": str(case_uuid),
            "case_state": safety_case.case_state,
            "priority_code": safety_case.priority_code,
        }

    elif payload.tool_name == "fetch_local_hotlines":
        country = str(args.get("country", "IN")).upper()
        res_q = await db.execute(
            select(CrisisResource)
            .where(CrisisResource.verification_state == "verified")
            .order_by(desc(CrisisResource.last_verified_at))
            .limit(10)
        )
        db_resources = res_q.scalars().all()
        hotlines = (
            [
                {
                    "name": r.display_name,
                    "number": (r.contact_details or {}).get("phone") or (r.contact_details or {}).get("number") or "14416",
                    "hours": "24/7",
                    "country": r.region_code,
                }
                for r in db_resources
            ]
            if db_resources
            else (
                [
                    {"name": "Tele-MANAS (Govt. of India)", "number": "14416 / +91 9999 666 555", "hours": "24/7"},
                    {"name": "National Emergency", "number": "112", "hours": "24/7"},
                ]
                if country == "IN"
                else [
                    {"name": "Suicide & Crisis Lifeline", "number": "988", "hours": "24/7"},
                    {"name": "Emergency Services", "number": "911 / 112", "hours": "24/7"},
                ]
            )
        )
        result = {"country": country, "hotlines": hotlines, "from_db": bool(db_resources)}

    # Persist every MCP tool call to PostgreSQL telemetry log and publish SSE event
    latency_ms = round((time.perf_counter() - t0) * 1000, 3)
    sanitized_args = {k: (str(v)[:120] if isinstance(v, str) else v) for k, v in args.items() if k != "auth_token"}
    try:
        inv = McpToolInvocation(
            id=uuid.uuid4(),
            tool_name=payload.tool_name,
            suite=suite,
            actor_id=actor_id,
            member_id=target_member,
            status="ok",
            arguments_json=sanitized_args,
            result_json={k: v for k, v in result.items() if k != "listeners" and k != "slots"},
            latency_ms=latency_ms,
        )
        db.add(inv)
        await db.commit()
    except Exception:
        await db.rollback()

    orchestration_event_bus.publish(
        "mcp_invocation",
        {
            "tool_name": payload.tool_name,
            "suite": suite,
            "member_id": target_member,
            "latency_ms": latency_ms,
            "status": "ok",
        },
    )

    return McpCallResponse(
        tool_name=payload.tool_name,
        suite=suite,
        result=result,
        executed_at=now,
    )
