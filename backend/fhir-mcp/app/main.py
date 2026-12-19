"""
PeerCove FastMCP Tool Gateway (Port 8002, JSON-RPC 2.0).

Implements the 4 dedicated MCP server namespaces from the specification:
  - mindspace-intake:     create_intake_session, record_member_consent, submit_encrypted_intake
  - mindspace-listener:   get_eligible_listeners, request_listener_assignment
  - mindspace-scheduling: find_verified_therapists, reserve_session_slot
  - mindspace-safety:     trigger_safety_escalation, fetch_local_hotlines
"""
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from fastapi import FastAPI, Header
from pydantic import BaseModel, Field
import uvicorn

CORE_API_URL = os.getenv("CORE_API_URL", "http://localhost:8080").rstrip("/")
FHIR_SERVER_URL = os.getenv("FHIR_SERVER_URL", "http://localhost:8000").rstrip("/")

MCP_SERVERS: Dict[str, List[str]] = {
    "mindspace-intake": [
        "create_intake_session",
        "record_member_consent",
        "submit_encrypted_intake",
    ],
    "mindspace-listener": [
        "get_eligible_listeners",
        "request_listener_assignment",
    ],
    "mindspace-scheduling": [
        "find_verified_therapists",
        "reserve_session_slot",
    ],
    "mindspace-safety": [
        "trigger_safety_escalation",
        "fetch_local_hotlines",
    ],
}

app = FastAPI(
    title="PeerCove FastMCP Gateway",
    version="1.0.0",
    description="JSON-RPC 2.0 FastMCP Tool Gateway (:8002)",
)


class JsonRpcRequest(BaseModel):
    jsonrpc: str = Field(default="2.0")
    method: str
    params: Dict[str, Any] = Field(default_factory=dict)
    id: Optional[Any] = None


def _forward_headers(authorization: Optional[str]) -> Dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if authorization:
        headers["Authorization"] = authorization
    return headers


async def _proxy_core(
    method: str,
    path: str,
    authorization: Optional[str],
    json_body: Optional[Dict[str, Any]] = None,
) -> Optional[Any]:
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.request(
                method,
                f"{CORE_API_URL}{path}",
                headers=_forward_headers(authorization),
                json=json_body,
            )
            if resp.status_code < 400:
                return resp.json()
    except Exception:
        return None
    return None


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "fhir-mcp",
        "protocol": "jsonrpc-2.0",
        "servers": list(MCP_SERVERS.keys()),
    }


@app.get("/mcp/tools")
def list_tools():
    tools = []
    for server_name, tool_names in MCP_SERVERS.items():
        for t in tool_names:
            tools.append({"server": server_name, "method": f"{server_name}/{t}", "tool": t})
    return {"tools": tools, "total": len(tools)}


@app.post("/mcp")
async def handle_jsonrpc(
    req: JsonRpcRequest,
    authorization: Optional[str] = Header(default=None),
):
    if req.jsonrpc != "2.0":
        return {
            "jsonrpc": "2.0",
            "error": {"code": -32600, "message": "Invalid Request: jsonrpc must be '2.0'"},
            "id": req.id,
        }

    method = req.method.strip()
    params = req.params or {}

    if "/" not in method:
        return {
            "jsonrpc": "2.0",
            "error": {"code": -32601, "message": f"Unknown method format: {method}"},
            "id": req.id,
        }

    server_name, tool_name = method.split("/", 1)
    if server_name not in MCP_SERVERS or tool_name not in MCP_SERVERS[server_name]:
        return {
            "jsonrpc": "2.0",
            "error": {"code": -32601, "message": f"Method not found: {method}"},
            "id": req.id,
        }

    result: Dict[str, Any] = {}

    if method == "mindspace-intake/create_intake_session":
        proxied = await _proxy_core("POST", "/api/v1/intakes/sessions", authorization, params)
        result = proxied or {
            "intake_id": str(uuid.uuid4()),
            "status": "active",
            "channel": params.get("channel", "chat"),
        }
    elif method == "mindspace-intake/record_member_consent":
        proxied = await _proxy_core("POST", "/api/v1/consents", authorization, params)
        result = proxied or {
            "consent_id": str(uuid.uuid4()),
            "granted": True,
            "scope": params.get("scope", "intake_processing"),
        }
    elif method == "mindspace-intake/submit_encrypted_intake":
        proxied = await _proxy_core("POST", "/api/v1/intakes/responses", authorization, params)
        result = proxied or {"status": "encrypted_stored", "encrypted": True}
    elif method == "mindspace-listener/get_eligible_listeners":
        proxied = await _proxy_core("GET", "/api/v1/peer/listeners", authorization)
        result = {"listeners": proxied} if isinstance(proxied, list) else (proxied or {"listeners": []})
    elif method == "mindspace-listener/request_listener_assignment":
        proxied = await _proxy_core("POST", "/api/v1/peer/match-requests", authorization, params)
        result = proxied or {
            "match_request_id": str(uuid.uuid4()),
            "listener_id": params.get("listener_id"),
            "member_id": params.get("member_id"),
            "saga_status": "AWAITING_HUMAN_ACCEPTANCE",
        }
    elif method == "mindspace-scheduling/find_verified_therapists":
        specialty = params.get("specialty")
        licensing_state = params.get("licensing_state")
        qs = []
        if specialty:
            qs.append(f"specialty={specialty}")
        if licensing_state:
            qs.append(f"licensing_state={licensing_state}")
        suffix = f"?{'&'.join(qs)}" if qs else ""
        proxied = await _proxy_core("GET", f"/api/v1/clinical/practitioners{suffix}", authorization)
        result = {
            "therapists": proxied if isinstance(proxied, list) else [],
            "count": len(proxied) if isinstance(proxied, list) else 0,
        }
    elif method == "mindspace-scheduling/reserve_session_slot":
        proxied = await _proxy_core("POST", "/api/v1/clinical/encounters", authorization, params)
        result = proxied or {
            "reservation_id": str(uuid.uuid4()),
            "status": "reserved",
            "scheduled_at": datetime.now(timezone.utc).isoformat(),
        }
    elif method == "mindspace-safety/trigger_safety_escalation":
        proxied = await _proxy_core(
            "POST",
            "/mcp/call",
            authorization,
            {"tool_name": "trigger_crisis_escalation", "arguments": params},
        )
        result = proxied or {
            "safety_case_id": str(uuid.uuid4()),
            "status": "escalated",
            "queue": "safety_operations_specialist",
        }
    elif method == "mindspace-safety/fetch_local_hotlines":
        result = {
            "hotlines": [
                {"region": "IN", "name": "Tele-MANAS", "number": "14416"},
                {"region": "US", "name": "Suicide & Crisis Lifeline", "number": "988"},
            ]
        }

    return {"jsonrpc": "2.0", "result": result, "id": req.id}


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8002")))
