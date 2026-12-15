"""Tests for BUG-4: Loopback proxy bypass across PyJWKClient and httpx clients."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Tuple

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519
from jwt.algorithms import OKPAlgorithm

from src import auth as auth_mod
from src import main as main_mod
from src import orchestrator as orch_mod
from src.tools import core_tools
from src.tools.mcp_client import PeerCoveMCPClient


def _start_server(handler_cls) -> Tuple[ThreadingHTTPServer, int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


@pytest.fixture
def forbidden_proxy(monkeypatch):
    """Starts a real HTTP proxy that rejects every request with 403 Forbidden."""
    proxy_hits: List[str] = []

    class ForbiddenProxyHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            proxy_hits.append(f"GET {self.path}")
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b"Forbidden by test proxy")

        def do_POST(self):
            proxy_hits.append(f"POST {self.path}")
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b"Forbidden by test proxy")

        def do_PUT(self):
            proxy_hits.append(f"PUT {self.path}")
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b"Forbidden by test proxy")

        def do_CONNECT(self):
            proxy_hits.append(f"CONNECT {self.path}")
            self.send_response(403)
            self.end_headers()

        def log_message(self, format, *args):
            return

    server, port = _start_server(ForbiddenProxyHandler)
    proxy_url = f"http://127.0.0.1:{port}"
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(key, proxy_url)
    for key in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(key, raising=False)
    try:
        yield proxy_hits, proxy_url
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    "url,expected",
    [
        ("http://localhost:5001/api/auth/jwks", True),
        ("http://127.0.0.1:8080/mcp/call", True),
        ("http://[::1]:5001/api/auth/jwks", True),
        ("https://sub.localhost:8443/api", True),
        ("http://127.0.1.5:9000/health", True),
        ("https://iam.peercove.org/api/auth/jwks", False),
        ("http://core.internal:8080/mcp/call", False),
        ("", False),
        (None, False),
    ],
)
def test_is_loopback_url(url, expected):
    assert auth_mod._is_loopback_url(url) is expected


def test_loopback_pyjwk_client_bypasses_forbidden_proxy_and_recreates_on_url_change(
    monkeypatch, forbidden_proxy
):
    proxy_hits, _ = forbidden_proxy

    private_key = ed25519.Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    jwk_dict = OKPAlgorithm.to_jwk(public_key, as_dict=True)
    jwk_dict["kid"] = "kid-loopback-1"
    jwk_dict["use"] = "sig"
    jwks_payload = json.dumps({"keys": [jwk_dict]}).encode("utf-8")

    jwks_hits: List[str] = []

    class JWKSHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            jwks_hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(jwks_payload)

        def log_message(self, format, *args):
            return

    jwks_server, jwks_port = _start_server(JWKSHandler)
    try:
        now = int(time.time())
        token = jwt.encode(
            {
                "sub": "usr-loopback-01",
                "iss": auth_mod.get_iam_issuer(),
                "aud": auth_mod.get_iam_audience(),
                "iat": now,
                "exp": now + 300,
            },
            private_key,
            algorithm="EdDSA",
            headers={"kid": "kid-loopback-1"},
        )

        auth_mod.set_jwks_client(None)
        url_127 = f"http://127.0.0.1:{jwks_port}/api/auth/jwks"
        monkeypatch.setenv("IAM_JWKS_URL", url_127)

        client1 = auth_mod.get_jwks_client()
        assert isinstance(client1, auth_mod.LoopbackSafePyJWKClient)
        assert client1.uri == url_127

        claims = auth_mod.verify_token(token)
        assert claims["sub"] == "usr-loopback-01"
        assert len(jwks_hits) == 1
        assert proxy_hits == []

        # Changing IAM_JWKS_URL recreates the singleton with the new URL
        url_localhost = f"http://localhost:{jwks_port}/api/auth/jwks"
        monkeypatch.setenv("IAM_JWKS_URL", url_localhost)
        client2 = auth_mod.get_jwks_client()
        assert client2 is not client1
        assert isinstance(client2, auth_mod.LoopbackSafePyJWKClient)
        assert client2.uri == url_localhost

        claims2 = auth_mod.verify_token(token)
        assert claims2["sub"] == "usr-loopback-01"
        assert len(jwks_hits) == 2
        assert proxy_hits == []
    finally:
        auth_mod.set_jwks_client(None)
        jwks_server.shutdown()
        jwks_server.server_close()


@pytest.mark.asyncio
async def test_loopback_httpx_clients_bypass_forbidden_proxy(monkeypatch, forbidden_proxy):
    proxy_hits, _ = forbidden_proxy
    engine3_hits: List[Tuple[str, str]] = []

    class Engine3Handler(BaseHTTPRequestHandler):
        def _send_json(self, payload: Dict[str, Any], code: int = 200):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            engine3_hits.append(("GET", self.path))
            if self.path == "/mcp/tools":
                self._send_json({"tools": [{"name": "calculate_triage_score"}]})
            elif self.path.startswith("/api/v1/orchestration/checkpoints/"):
                self._send_json({"found": True, "state_json": {"messages": [{"role": "user", "content": "hi"}]}})
            elif self.path == "/api/v1/wellbeing/moods":
                self._send_json([{"scale_value": 7}])
            else:
                self._send_json({"ok": True})

        def do_POST(self):
            engine3_hits.append(("POST", self.path))
            if self.path == "/mcp/call":
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length > 0 else b"{}"
                req_json = json.loads(raw.decode("utf-8"))
                if "jsonrpc" in req_json:
                    self._send_json({"jsonrpc": "2.0", "id": req_json.get("id"), "result": {"ok": True}})
                else:
                    self._send_json({"status": "ok"})
            else:
                self._send_json({"status": "ok"})

        def do_PUT(self):
            engine3_hits.append(("PUT", self.path))
            self._send_json({"ok": True})

        def log_message(self, format, *args):
            return

    e3_server, e3_port = _start_server(Engine3Handler)
    try:
        base_url = f"http://127.0.0.1:{e3_port}"
        monkeypatch.setenv("CORE_API_URL", base_url)
        monkeypatch.setenv("MCP_GATEWAY_URL", f"{base_url}/mcp/call")

        mcp = PeerCoveMCPClient(timeout_seconds=2.0, max_retries=0)
        tools = await mcp.list_tools()
        assert tools == [{"name": "calculate_triage_score"}]

        rpc_res = await mcp.invoke_tool("intake", "record_intake_response", {"response": "hi"})
        assert rpc_res == {"ok": True}

        core_res = await mcp.call_core_mcp("calculate_triage_score", {"distress_level": 3})
        assert core_res == {"status": "ok"}

        sync_res = mcp.call_core_mcp_sync("calculate_triage_score", {"distress_level": 3})
        assert sync_res == {"status": "ok"}

        cp = orch_mod.load_checkpoint_from_engine3("sess-proxy-1")
        assert cp == {"messages": [{"role": "user", "content": "hi"}]}

        await main_mod.report_agent_execution(
            session_id="sess-proxy-1",
            member_id="usr-loopback-01",
            active_node="intake",
            final_state={"active_tier": 1, "messages": []},
        )

        history = await core_tools.fetch_member_history("usr-loopback-01")
        assert history == [{"scale_value": 7}]

        assert proxy_hits == []
        assert ("GET", "/mcp/tools") in engine3_hits
        assert ("POST", "/mcp/call") in engine3_hits
        assert ("GET", "/api/v1/orchestration/checkpoints/sess-proxy-1") in engine3_hits
        assert ("POST", "/api/v1/orchestration/executions") in engine3_hits
        assert ("PUT", "/api/v1/orchestration/checkpoints/sess-proxy-1") in engine3_hits
        assert ("GET", "/api/v1/wellbeing/moods") in engine3_hits
    finally:
        e3_server.shutdown()
        e3_server.server_close()


@pytest.mark.asyncio
async def test_non_loopback_httpx_preserves_trust_env_true(monkeypatch):
    observed_trust_env: List[Tuple[str, bool]] = []

    class DummyResp:
        status_code = 200
        text = '{"ok": true}'

        def json(self):
            return {"ok": True, "tools": []}

        def raise_for_status(self):
            return None

    class SpyAsyncClient:
        def __init__(self, *args, **kwargs):
            observed_trust_env.append(("async", kwargs.get("trust_env", True)))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *_args, **_kwargs):
            return DummyResp()

        async def post(self, *_args, **_kwargs):
            return DummyResp()

        async def put(self, *_args, **_kwargs):
            return DummyResp()

    class SpySyncClient:
        def __init__(self, *args, **kwargs):
            observed_trust_env.append(("sync", kwargs.get("trust_env", True)))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, *_args, **_kwargs):
            return DummyResp()

        def post(self, *_args, **_kwargs):
            return DummyResp()

    monkeypatch.setattr(httpx, "AsyncClient", SpyAsyncClient)
    monkeypatch.setattr(httpx, "Client", SpySyncClient)

    monkeypatch.setenv("CORE_API_URL", "https://core.peercove.internal")
    monkeypatch.setenv("MCP_GATEWAY_URL", "https://core.peercove.internal/mcp/call")

    mcp = PeerCoveMCPClient(max_retries=0)
    await mcp.list_tools()
    await mcp.invoke_tool("intake", "test", {})
    await mcp.call_core_mcp("test", {})
    mcp.call_core_mcp_sync("test", {})
    orch_mod.load_checkpoint_from_engine3("sess-non-loopback")
    await main_mod.report_agent_execution("sess-non-loopback", "m1", "intake", {"messages": []})

    assert observed_trust_env == [
        ("async", True),
        ("async", True),
        ("async", True),
        ("sync", True),
        ("sync", True),
        ("async", True),
    ]
