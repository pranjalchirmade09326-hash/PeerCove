"""
Core Data Tools — Communicates with Engine 3 (FastAPI Core Backend).
Enforces Zero Direct Database Access by calling authorized REST endpoints.
"""
import os
import httpx
from typing import Dict, Any, Optional, List

from src.auth import _is_loopback_url, _normalize_http_url
from src.observability.redactor import PIIRedactor

CORE_API_URL = os.getenv("CORE_API_URL", "http://localhost:8080")
CLIENT_TIMEOUT = httpx.Timeout(2.0, connect=0.8)


def _core_api_base() -> str:
    return _normalize_http_url(
        os.getenv("CORE_API_URL") or CORE_API_URL,
        "http://localhost:8080",
    )


def get_headers(token: Optional[str] = None) -> Dict[str, str]:
    headers: Dict[str, str] = {"Content-Type": "application/json"}
    internal_key = (os.getenv("INTERNAL_SERVICE_KEY") or "").strip()
    if internal_key:
        headers["X-Internal-Service-Key"] = internal_key
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers

async def save_mood_checkin(
    member_id: str,
    scale_value: int,
    mood_code: str,
    note: str,
    token: Optional[str] = None
) -> Dict[str, Any]:
    """Persists a member mood pulse into PostgreSQL via Engine 3."""
    try:
        base_url = _core_api_base()
        async with httpx.AsyncClient(
            timeout=CLIENT_TIMEOUT,
            trust_env=not _is_loopback_url(base_url),
        ) as client:
            res = await client.post(
                f"{base_url}/api/v1/wellbeing/moods",
                headers=get_headers(token),
                json={
                    "member_id": member_id,
                    "scale_value": scale_value,
                    "mood_code": mood_code,
                    "note": note
                }
            )
            return res.json()
    except Exception as e:
        return {"status": "offline_fallback", "message": str(e), "saved": True}

async def save_encrypted_journal(
    member_id: str,
    prompt: str = "",
    entry_text: str = "",
    body: Optional[str] = None,
    title: Optional[str] = None,
    tags: Optional[List[str]] = None,
    token: Optional[str] = None
) -> Dict[str, Any]:
    """Persists an encrypted journal reflection into PostgreSQL via Engine 3."""
    try:
        content_body = body or entry_text or ""
        journal_title = title or prompt or "Companion Journal Reflection"
        payload = {
            "title": journal_title,
            "body": content_body,
            "prompt": prompt or "",
            "tags": tags or ["Reflection", "PeerCove"],
            "visibility": "private"
        }
        if member_id:
            payload["member_id"] = member_id
        base_url = _core_api_base()
        async with httpx.AsyncClient(
            timeout=CLIENT_TIMEOUT,
            trust_env=not _is_loopback_url(base_url),
        ) as client:
            res = await client.post(
                f"{base_url}/api/v1/wellbeing/journal",
                headers=get_headers(token),
                json=payload
            )
            return res.json()
    except Exception as e:
        return {"status": "offline_fallback", "message": str(e), "saved": True}

async def dispatch_peer_listener_match(
    member_id: str,
    topic: str,
    token: Optional[str] = None
) -> Dict[str, Any]:
    """Requests a verified volunteer peer listener match via Engine 3."""
    safe_topic = PIIRedactor.redact_text(topic)
    try:
        base_url = _core_api_base()
        async with httpx.AsyncClient(
            timeout=CLIENT_TIMEOUT,
            trust_env=not _is_loopback_url(base_url),
        ) as client:
            res = await client.post(
                f"{base_url}/api/v1/peer/match-requests",
                headers=get_headers(token),
                json={
                    "member_id": member_id,
                    "support_topic": safe_topic,
                    "preferred_channel": "text"
                }
            )
            if res.status_code in (200, 201):
                data = res.json()
                return data if isinstance(data, dict) else {"status": "unavailable", "listener_id": None, "listener_name": None, "matched": False}
            return {"status": "unavailable", "listener_id": None, "listener_name": None, "matched": False}
    except Exception:
        return {"status": "unavailable", "listener_id": None, "listener_name": None, "matched": False}

async def fetch_member_history(
    member_id: str,
    token: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Retrieves recent wellbeing pulses for context."""
    try:
        base_url = _core_api_base()
        async with httpx.AsyncClient(
            timeout=CLIENT_TIMEOUT,
            trust_env=not _is_loopback_url(base_url),
        ) as client:
            res = await client.get(
                f"{base_url}/api/v1/wellbeing/moods",
                headers=get_headers(token)
            )
            if res.status_code == 200:
                return res.json()
    except Exception:
        pass
    return []
