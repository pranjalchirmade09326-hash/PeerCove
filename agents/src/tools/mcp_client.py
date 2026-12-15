"""
Model Context Protocol (MCP) Tool Integration Layer.
Agents interact with domain microservices strictly via JSON-RPC 2.0 over MCP
or Engine 3's authenticated /mcp/call gateway, with exponential backoff retries.
"""
import asyncio
import logging
import os
import uuid
from typing import Any, Dict, List, Optional

import httpx

from src.auth import _is_loopback_url, _normalize_http_url

logger = logging.getLogger(__name__)


class MCPToolExecutionError(Exception):
    """Raised when an MCP tool call returns a JSON-RPC or HTTP error."""


def resolve_mcp_gateway_url() -> str:
    explicit_gateway = (os.getenv("MCP_GATEWAY_URL") or "").strip()
    if explicit_gateway:
        return _normalize_http_url(explicit_gateway, "http://localhost:8080/mcp/call")
    core_base = _normalize_http_url(
        os.getenv("CORE_API_URL"),
        "http://localhost:8080",
    )
    return f"{core_base}/mcp/call"


def get_internal_service_headers(
    base_headers: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Builds headers forwarding X-Internal-Service-Key when configured."""
    headers: Dict[str, str] = dict(base_headers or {})
    internal_key = (os.getenv("INTERNAL_SERVICE_KEY") or "").strip()
    if internal_key:
        headers["X-Internal-Service-Key"] = internal_key
    return headers


class PeerCoveMCPClient:
    """Async & Sync MCP client for invoking authorized domain tools with JWT ABAC propagation."""

    def __init__(
        self,
        mcp_gateway_url: Optional[str] = None,
        timeout_seconds: float = 2.5,
        max_retries: int = 2,
    ):
        self.gateway_url = mcp_gateway_url or resolve_mcp_gateway_url()
        self.timeout = httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 2.0))
        self.max_retries = max_retries

    async def list_tools(self) -> List[Dict[str, Any]]:
        """Fetches the typed MCP tool catalog from Engine 3's /mcp/tools endpoint."""
        tools_url = self.gateway_url.rstrip("/").rsplit("/call", 1)[0] + "/tools"
        headers = get_internal_service_headers()
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout,
                    trust_env=not _is_loopback_url(tools_url),
                ) as client:
                    res = await client.get(tools_url, headers=headers)
                    if res.status_code == 200:
                        data = res.json()
                        return data if isinstance(data, list) else data.get("tools", [])
                    logger.warning(f"[mcp-client] GET {tools_url} returned {res.status_code}")
            except Exception as exc:
                logger.warning(f"[mcp-client] GET {tools_url} attempt {attempt + 1} failed: {exc}")
                if attempt < self.max_retries:
                    await asyncio.sleep(0.1 * (2**attempt))
        return []

    async def invoke_tool(
        self,
        server_name: str,
        tool_name: str,
        arguments: Dict[str, Any],
        auth_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Executes an authorized MCP tool call against the FastMCP gateway.
        Passes caller JWT claims for server-side ABAC validation.
        """
        payload = {
            "jsonrpc": "2.0",
            "method": f"{server_name}/{tool_name}",
            "params": arguments,
            "id": f"mcp-{uuid.uuid4().hex[:8]}",
        }
        headers = get_internal_service_headers({"Content-Type": "application/json"})
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"

        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout,
                    trust_env=not _is_loopback_url(self.gateway_url),
                ) as client:
                    response = await client.post(
                        self.gateway_url, json=payload, headers=headers
                    )
                    response.raise_for_status()
                    res_data = response.json()
                    if "error" in res_data:
                        raise MCPToolExecutionError(
                            f"MCP Tool Execution Error: {res_data['error']}"
                        )
                    return res_data.get("result", res_data)
            except MCPToolExecutionError:
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(0.1 * (2**attempt))

        raise MCPToolExecutionError(
            f"MCP Tool '{server_name}/{tool_name}' failed after {self.max_retries + 1} attempts: {last_exc}"
        )

    async def call_core_mcp(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        auth_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Invokes Engine 3's typed /mcp/call REST endpoint using exponential backoff retries.
        """
        headers = get_internal_service_headers({"Content-Type": "application/json"})
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"

        payload = {"tool_name": tool_name, "arguments": arguments}
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout,
                    trust_env=not _is_loopback_url(self.gateway_url),
                ) as client:
                    response = await client.post(
                        self.gateway_url, json=payload, headers=headers
                    )
                    response.raise_for_status()
                    return response.json()
            except Exception as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(0.1 * (2**attempt))

        raise MCPToolExecutionError(
            f"Core MCP tool '{tool_name}' failed: {last_exc}"
        )

    def call_core_mcp_sync(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        auth_token: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Non-throwing synchronous helper for LangGraph sync nodes to invoke Engine 3's
        /mcp/call gateway cleanly without spawning nested asyncio event loops.
        """
        headers = get_internal_service_headers({"Content-Type": "application/json"})
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"
        try:
            with httpx.Client(
                timeout=self.timeout,
                trust_env=not _is_loopback_url(self.gateway_url),
            ) as client:
                response = client.post(
                    self.gateway_url,
                    json={"tool_name": tool_name, "arguments": arguments},
                    headers=headers,
                )
                if response.status_code == 200:
                    return response.json()
        except Exception:
            pass
        return None


# Backwards-compatible alias
MindSpaceMCPClient = PeerCoveMCPClient
