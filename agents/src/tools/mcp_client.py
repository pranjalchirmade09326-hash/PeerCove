"""
Model Context Protocol (MCP) Tool Integration Layer.
Agents interact with domain microservices strictly via JSON-RPC 2.0 over MCP
or Engine 3's authenticated /mcp/call gateway, with exponential backoff retries.
"""
import asyncio
import os
import uuid
from typing import Any, Dict, Optional

import httpx


class MCPToolExecutionError(Exception):
    """Raised when an MCP tool call returns a JSON-RPC or HTTP error."""


class MindSpaceMCPClient:
    """Async MCP client for invoking authorized domain tools with JWT ABAC propagation."""

    def __init__(
        self,
        mcp_gateway_url: Optional[str] = None,
        timeout_seconds: float = 2.5,
        max_retries: int = 2,
    ):
        self.gateway_url = mcp_gateway_url or os.getenv(
            "MCP_GATEWAY_URL",
            f"{os.getenv('CORE_API_URL', 'http://localhost:8080')}/mcp/call",
        )
        self.timeout = httpx.Timeout(timeout_seconds, connect=1.0)
        self.max_retries = max_retries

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
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"

        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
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
        Invokes Engine 3's typed /mcp/call REST endpoint using the same retry policy.
        """
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"

        payload = {"tool_name": tool_name, "arguments": arguments}
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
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
