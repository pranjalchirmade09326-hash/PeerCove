from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import ssl
import threading
import uuid
from unittest.mock import MagicMock

import jwt
from jwt.exceptions import PyJWKClientConnectionError
import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.core import database, security
from app.core.config import settings
from app.core.security import (
    decrypt_content,
    decode_verified_jwt,
    encrypt_content,
    get_current_user_id,
    get_encryption_keys,
    require_role,
)
from app.main import app
from app.routers.peer import extract_ws_user_id
from tests.conftest import run_async


def _make_ed25519_keypair_and_token(sub: str, role: str = "member", expired: bool = False, private_key=None):
    if private_key is None:
        private_key = ed25519.Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    now = datetime.now(timezone.utc)
    exp = now - timedelta(minutes=5) if expired else now + timedelta(minutes=15)
    token = jwt.encode(
        {
            "sub": sub,
            "role": role,
            "iss": settings.AUTH_ISSUER,
            "aud": settings.AUTH_AUDIENCE,
            "iat": int(now.timestamp()),
            "exp": int(exp.timestamp()),
        },
        private_key,
        algorithm="EdDSA",
        headers={"kid": "test-ed25519-kid"},
    )
    return public_key, token, private_key


def test_encryption_roundtrip():
    original_text = "PeerCove confidential emotional reflection note"
    packed, key_ver = encrypt_content(original_text)
    assert packed is not None
    assert key_ver == security.CURRENT_KEY_VERSION
    
    decrypted = decrypt_content(packed, key_ver)
    assert decrypted == original_text

    # Empty plaintext roundtrip verification
    empty_packed, empty_ver = encrypt_content("")
    assert len(empty_packed) == 28
    assert decrypt_content(empty_packed, empty_ver) == ""

def test_decryption_invalid():
    assert decrypt_content(None, "v1") is None
    assert decrypt_content(b"too_short", "v1") is None

def test_encryption_keys():
    keys = get_encryption_keys()
    assert security.CURRENT_KEY_VERSION in keys
    assert len(keys[security.CURRENT_KEY_VERSION]) == 32

def test_token_decoding_logic():
    token = jwt.encode({"sub": "usr-custom-member-42"}, "secret_key_at_least_32_bytes_long_peercove_secret", algorithm="HS256")
    unverified = jwt.decode(token, options={"verify_signature": False})
    assert unverified.get("sub") == "usr-custom-member-42"


def test_security_production_fail_closed_jwt_and_headers(monkeypatch):
    """Verify production mode never falls back to unverified JWTs, x-user-id headers, or demo users."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(security, "_get_jwks_client", lambda: None)

    unsigned_or_hs = jwt.encode({"sub": "usr-spoofed", "role": "platform_administrator"}, "secret_key_at_least_32_bytes_long_peercove_secret", algorithm="HS256")
    assert decode_verified_jwt(unsigned_or_hs) is None
    assert decode_verified_jwt("dev-jwt-token") is None

    req = MagicMock()
    req.headers = {"x-user-id": "usr-spoofed", "x-peercove-role": "platform_administrator"}

    with pytest.raises(HTTPException) as exc1:
        run_async(get_current_user_id(req, None))
    assert exc1.value.status_code == 401

    with pytest.raises(HTTPException) as exc2:
        run_async(get_current_user_id(req, HTTPAuthorizationCredentials(scheme="Bearer", credentials=unsigned_or_hs)))
    assert exc2.value.status_code == 401

    guard = require_role(["platform_administrator"])
    with pytest.raises(HTTPException) as exc3:
        run_async(guard(req, None))
    assert exc3.value.status_code == 401


def test_security_production_accepts_verified_ed25519_jwt_and_enforces_roles(monkeypatch):
    """Verify production accepts cryptographically verified Ed25519 JWTs and rejects wrong roles/expired JWTs."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    pub_key, valid_admin_jwt, priv_key = _make_ed25519_keypair_and_token("usr-real-admin", role="platform_administrator")
    _, valid_member_jwt, _ = _make_ed25519_keypair_and_token("usr-real-member", role="member", private_key=priv_key)
    _, expired_jwt, _ = _make_ed25519_keypair_and_token("usr-real-admin", role="platform_administrator", expired=True, private_key=priv_key)

    fake_signing_key = MagicMock()
    fake_signing_key.key = pub_key
    fake_client = MagicMock()
    fake_client.get_signing_key_from_jwt.return_value = fake_signing_key
    monkeypatch.setattr(security, "_get_jwks_client", lambda: fake_client)

    req = MagicMock()
    req.headers = {"x-user-id": "usr-ignored-spoof", "x-peercove-role": "platform_administrator"}

    sub = run_async(get_current_user_id(req, HTTPAuthorizationCredentials(scheme="Bearer", credentials=valid_member_jwt)))
    assert sub == "usr-real-member"

    # Expired JWT rejected
    with pytest.raises(HTTPException) as exc_exp:
        run_async(get_current_user_id(req, HTTPAuthorizationCredentials(scheme="Bearer", credentials=expired_jwt)))
    assert exc_exp.value.status_code == 401

    # Role guard rejects member JWT even if x-peercove-role spoof header is platform_administrator
    guard = require_role(["platform_administrator"])
    with pytest.raises(HTTPException) as exc_role:
        run_async(guard(req, HTTPAuthorizationCredentials(scheme="Bearer", credentials=valid_member_jwt)))
    assert exc_role.value.status_code == 403

    # Role guard accepts verified admin JWT
    role = run_async(guard(req, HTTPAuthorizationCredentials(scheme="Bearer", credentials=valid_admin_jwt)))
    assert role == "platform_administrator"


def test_require_role_non_prod_never_defaults_missing_role_to_admin(monkeypatch):
    """Verify non-production requires explicit role header or token claim (no platform_administrator default)."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    req = MagicMock()
    req.headers = {}
    guard = require_role(["platform_administrator"])
    with pytest.raises(HTTPException) as exc:
        run_async(guard(req, None))
    assert exc.value.status_code == 403


def test_ws_extract_user_id_production_verifies_jwt_and_rejects_headers(monkeypatch):
    """Verify extract_ws_user_id fails closed on headers/query user_id/unverified JWT in production."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    pub_key, valid_jwt, _ = _make_ed25519_keypair_and_token("usr-ws-verified-01")

    fake_signing_key = MagicMock()
    fake_signing_key.key = pub_key
    fake_client = MagicMock()
    fake_client.get_signing_key_from_jwt.return_value = fake_signing_key
    monkeypatch.setattr(security, "_get_jwks_client", lambda: fake_client)

    ws_hdr = MagicMock()
    ws_hdr.headers = {"x-user-id": "usr-spoof"}
    ws_hdr.query_params = {}
    assert extract_ws_user_id(ws_hdr) is None

    ws_q = MagicMock()
    ws_q.headers = {}
    ws_q.query_params = {"user_id": "usr-spoof"}
    assert extract_ws_user_id(ws_q) is None

    ws_bad_tok = MagicMock()
    ws_bad_tok.headers = {}
    ws_bad_tok.query_params = {"token": "a.b.c"}
    assert extract_ws_user_id(ws_bad_tok) is None

    ws_ok = MagicMock()
    ws_ok.headers = {}
    ws_ok.query_params = {"token": valid_jwt}
    assert extract_ws_user_id(ws_ok) == "usr-ws-verified-01"


def test_orchestration_endpoints_enforce_internal_service_key_and_allow_offline_tests(client, monkeypatch):
    """Verify /api/v1/orchestration/* enforces X-Internal-Service-Key when set/prod and preserves offline tests."""
    # 1. Offline non-prod with INTERNAL_SERVICE_KEY unset -> works
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_KEY", None)
    r_offline = client.post(
        "/api/v1/orchestration/executions",
        json={"session_id": "sess-offline-1", "member_id": "usr-demo-member-01"},
    )
    assert r_offline.status_code == 200

    # 2. Configured INTERNAL_SERVICE_KEY -> rejects missing (401) & wrong (403), accepts valid (200)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_KEY", "orch-test-secret-2026")

    assert client.get("/api/v1/orchestration/live").status_code == 401
    assert client.post("/api/v1/orchestration/executions", json={"session_id": "s1"}).status_code == 401
    assert client.put("/api/v1/orchestration/checkpoints/t1", json={"member_id": "m1"}).status_code == 401
    assert client.get("/api/v1/orchestration/checkpoints/t1").status_code == 401
    assert client.get("/api/v1/orchestration/stream").status_code == 401

    assert (
        client.get(
            "/api/v1/orchestration/live",
            headers={"X-Internal-Service-Key": "wrong"},
        ).status_code
        == 403
    )

    r_exec = client.post(
        "/api/v1/orchestration/executions",
        headers={"X-Internal-Service-Key": "orch-test-secret-2026"},
        json={"session_id": "sess-auth-1", "member_id": "usr-demo-member-01", "active_node": "intake"},
    )
    assert r_exec.status_code == 200

    r_cp = client.put(
        "/api/v1/orchestration/checkpoints/sess-auth-1",
        headers={"X-Internal-Service-Key": "orch-test-secret-2026"},
        json={"member_id": "usr-demo-member-01", "state_json": {"turn": 1}},
    )
    assert r_cp.status_code == 200

    r_cp_get = client.get(
        "/api/v1/orchestration/checkpoints/sess-auth-1",
        headers={"X-Internal-Service-Key": "orch-test-secret-2026"},
    )
    assert r_cp_get.status_code == 200
    assert r_cp_get.json()["found"] is True

    r_live = client.get(
        "/api/v1/orchestration/live",
        headers={"X-Internal-Service-Key": "orch-test-secret-2026"},
    )
    assert r_live.status_code == 200
    assert r_live.json()["stats"]["totalExecutions"] >= 1


def test_database_ssl_context_verifies_certificates():
    """Verify Neon TLS context requires certificate verification and hostname checking."""
    neon_args = database.build_connect_args(
        "postgresql+asyncpg://user:pass@ep-test-pooler.us-east-1.aws.neon.tech/neondb?ssl=require"
    )
    assert "ssl" in neon_args
    ctx = neon_args["ssl"]
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True

    sslmode_args = database.build_connect_args(
        "postgresql+asyncpg://user:pass@db.example.com/peercove?sslmode=require"
    )
    assert "ssl" in sslmode_args
    assert sslmode_args["ssl"].verify_mode == ssl.CERT_REQUIRED
    assert sslmode_args["ssl"].check_hostname is True

    local_args = database.build_connect_args("postgresql+asyncpg://peercove:pw@localhost:5433/peercove")
    assert local_args == {}


def test_duplicate_routes_resolved_and_privacy_requests_db_backed(client):
    """Verify /listeners/me/toggle-active is registered once and /members/me/privacy-requests persists to DB."""
    from app.routers import operations, peer

    toggle_routes = [
        r
        for r in list(peer.router.routes) + list(operations.router.routes)
        if getattr(r, "path", None) == "/api/v1/listeners/me/toggle-active"
    ]
    assert len(toggle_routes) == 1
    assert "/api/v1/listeners/me/toggle-active" in app.openapi()["paths"]

    res = client.post(
        "/api/v1/members/me/privacy-requests",
        headers={"x-user-id": "usr-demo-member-01"},
        json={"request_type": "export", "reason": "E2E audit check"},
    )
    assert res.status_code == 200
    created = res.json()
    assert created["status"] == "submitted"
    assert created["request_type"] == "export"

    listed = client.get(
        "/api/v1/members/me/privacy-requests",
        headers={"x-user-id": "usr-demo-member-01"},
    )
    assert listed.status_code == 200
    assert any(item["id"] == created["id"] for item in listed.json())


def test_is_loopback_url_variants():
    assert security._is_loopback_url("http://localhost:5001/api/auth/jwks") is True
    assert security._is_loopback_url("http://127.0.0.1:5001/api/auth/jwks") is True
    assert security._is_loopback_url("http://[::1]:5001/api/auth/jwks") is True
    assert security._is_loopback_url("https://auth.peercove.com/api/auth/jwks") is False
    assert security._is_loopback_url("") is False


def test_jwks_client_bypasses_http_proxy_for_loopback_localhost(monkeypatch):
    """Verify LoopbackSafePyJWKClient and _get_jwks_client bypass HTTP_PROXY for localhost JWKS URLs."""
    pub_key, valid_jwt, _ = _make_ed25519_keypair_and_token("usr-loopback-verified")
    jwk_dict = json.loads(jwt.algorithms.OKPAlgorithm.to_jwk(pub_key))
    jwk_dict["kid"] = "test-ed25519-kid"
    jwk_dict["use"] = "sig"
    jwks_payload = json.dumps({"keys": [jwk_dict]}).encode("utf-8")

    proxy_hits: list[str] = []
    jwks_hits: list[str] = []

    class RejectingProxyHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            proxy_hits.append(self.path)
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b"Forbidden by proxy")

        def log_message(self, format, *args):
            pass

    class LocalJwksHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            jwks_hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(jwks_payload)

        def log_message(self, format, *args):
            pass

    proxy_server = ThreadingHTTPServer(("127.0.0.1", 0), RejectingProxyHandler)
    jwks_server = ThreadingHTTPServer(("127.0.0.1", 0), LocalJwksHandler)
    proxy_thread = threading.Thread(target=proxy_server.serve_forever, daemon=True)
    jwks_thread = threading.Thread(target=jwks_server.serve_forever, daemon=True)
    proxy_thread.start()
    jwks_thread.start()

    try:
        proxy_url = f"http://127.0.0.1:{proxy_server.server_port}"
        localhost_jwks_url = f"http://localhost:{jwks_server.server_port}/api/auth/jwks"

        monkeypatch.setenv("HTTP_PROXY", proxy_url)
        monkeypatch.setenv("HTTPS_PROXY", proxy_url)
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)

        # Baseline: stock PyJWKClient hits proxy and fails with 403 -> PyJWKClientConnectionError
        stock_client = jwt.PyJWKClient(localhost_jwks_url, cache_jwk_set=False)
        with pytest.raises(PyJWKClientConnectionError):
            stock_client.fetch_data()
        assert len(proxy_hits) >= 1
        proxy_hits.clear()

        # Reset cached JWKS client singleton and point AUTH_JWKS_URL to localhost JWKS server
        monkeypatch.setattr(security, "_JWKS_CLIENT", None)
        monkeypatch.setattr(security, "_JWKS_CLIENT_URL", None)
        monkeypatch.setattr(settings, "AUTH_JWKS_URL", localhost_jwks_url)
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")

        client_obj = security._get_jwks_client()
        assert isinstance(client_obj, security.LoopbackSafePyJWKClient)

        claims = decode_verified_jwt(valid_jwt)
        assert claims is not None
        assert claims["sub"] == "usr-loopback-verified"
        assert proxy_hits == []
        assert jwks_hits == ["/api/auth/jwks"]

        # Verify _get_jwks_client also configures LoopbackSafePyJWKClient for canonical :5001 URL
        monkeypatch.setattr(security, "_JWKS_CLIENT", None)
        monkeypatch.setattr(security, "_JWKS_CLIENT_URL", None)
        monkeypatch.setattr(settings, "AUTH_JWKS_URL", "http://localhost:5001/api/auth/jwks")
        canonical_client = security._get_jwks_client()
        assert isinstance(canonical_client, security.LoopbackSafePyJWKClient)
    finally:
        proxy_server.shutdown()
        proxy_server.server_close()
        jwks_server.shutdown()
        jwks_server.server_close()
        security._JWKS_CLIENT = None
        security._JWKS_CLIENT_URL = None


def test_loopback_safe_jwks_client_delegates_non_loopback(monkeypatch):
    remote_client = security.LoopbackSafePyJWKClient("https://auth.example.com/.well-known/jwks.json")
    expected = {"keys": [{"kty": "OKP", "kid": "remote-1"}]}
    called = []

    def fake_super_fetch(self):
        called.append(self.uri)
        return expected

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fake_super_fetch)
    assert remote_client.fetch_data() == expected
    assert called == ["https://auth.example.com/.well-known/jwks.json"]


def test_decode_verified_jwt_production_strict_claims(monkeypatch):
    """Verify production enforces iss, aud, exp, and sub without falling back to unverified iss/aud."""
    pub_key, valid_jwt, priv_key = _make_ed25519_keypair_and_token("usr-strict-01", role="member")
    fake_signing_key = MagicMock()
    fake_signing_key.key = pub_key
    fake_client = MagicMock()
    fake_client.get_signing_key_from_jwt.return_value = fake_signing_key
    monkeypatch.setattr(security, "_get_jwks_client", lambda: fake_client)

    now = datetime.now(timezone.utc)
    exp = int((now + timedelta(minutes=15)).timestamp())

    wrong_aud = jwt.encode(
        {"sub": "usr-strict-01", "iss": settings.AUTH_ISSUER, "aud": "wrong-aud", "exp": exp},
        priv_key,
        algorithm="EdDSA",
        headers={"kid": "test-ed25519-kid"},
    )
    wrong_iss = jwt.encode(
        {"sub": "usr-strict-01", "iss": "https://evil.example.com", "aud": settings.AUTH_AUDIENCE, "exp": exp},
        priv_key,
        algorithm="EdDSA",
        headers={"kid": "test-ed25519-kid"},
    )
    missing_exp = jwt.encode(
        {"sub": "usr-strict-01", "iss": settings.AUTH_ISSUER, "aud": settings.AUTH_AUDIENCE},
        priv_key,
        algorithm="EdDSA",
        headers={"kid": "test-ed25519-kid"},
    )
    missing_sub = jwt.encode(
        {"iss": settings.AUTH_ISSUER, "aud": settings.AUTH_AUDIENCE, "exp": exp},
        priv_key,
        algorithm="EdDSA",
        headers={"kid": "test-ed25519-kid"},
    )

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert decode_verified_jwt(valid_jwt)["sub"] == "usr-strict-01"
    assert decode_verified_jwt(wrong_aud) is None
    assert decode_verified_jwt(wrong_iss) is None
    assert decode_verified_jwt(missing_exp) is None
    assert decode_verified_jwt(missing_sub) is None

    # Non-production still allows mixed-hostname iss/aud fallback when signature verifies
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    assert decode_verified_jwt(wrong_iss)["sub"] == "usr-strict-01"


def test_operations_and_peer_stream_rbac_enforcement(client, monkeypatch):
    """Verify RBAC & auth enforcement on /operations/*, /admin/*, and /peer/stream in production."""
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.delitem(app.dependency_overrides, get_current_user_id, raising=False)

    pub_key, member_jwt, priv_key = _make_ed25519_keypair_and_token("usr-demo-member-01", role="member")
    _, sup_jwt, _ = _make_ed25519_keypair_and_token("usr-demo-supervisor-01", role="listener_supervisor", private_key=priv_key)
    _, safety_jwt, _ = _make_ed25519_keypair_and_token("usr-demo-safety-01", role="safety_operations_specialist", private_key=priv_key)
    _, admin_jwt, _ = _make_ed25519_keypair_and_token("usr-demo-admin-01", role="platform_administrator", private_key=priv_key)

    fake_signing_key = MagicMock()
    fake_signing_key.key = pub_key
    fake_client = MagicMock()
    fake_client.get_signing_key_from_jwt.return_value = fake_signing_key
    monkeypatch.setattr(security, "_get_jwks_client", lambda: fake_client)

    # 1. Public emergency hotlines remain accessible without auth
    assert client.get("/api/v1/safety/resources").status_code == 200

    # 2. Unauthenticated requests fail closed (401)
    assert client.get("/api/v1/admin/roles").status_code == 401
    assert client.post("/api/v1/admin/kms/rotate").status_code == 401
    assert client.get("/api/v1/operations/supervisor/listeners").status_code == 401
    assert client.get("/api/v1/operations/safety/cases").status_code == 401
    assert client.get("/api/v1/peer/stream").status_code == 401

    # 3. Member JWT is rejected (403) on admin, supervisor, and safety routes
    mem_hdr = {"Authorization": f"Bearer {member_jwt}"}
    assert client.get("/api/v1/admin/roles", headers=mem_hdr).status_code == 403
    assert client.post("/api/v1/admin/kms/rotate", headers=mem_hdr).status_code == 403
    assert client.get("/api/v1/operations/supervisor/listeners", headers=mem_hdr).status_code == 403
    assert client.patch("/api/v1/operations/supervisor/conduct-reports/nonexistent", json={}, headers=mem_hdr).status_code == 403
    assert client.get("/api/v1/operations/safety/cases", headers=mem_hdr).status_code == 403
    assert client.get("/api/v1/operations/safety/followups", headers=mem_hdr).status_code == 403

    # Member can still create conduct reports and subscribe to /api/v1/peer/stream
    conduct_res = client.post(
        "/api/v1/operations/supervisor/conduct-reports",
        headers=mem_hdr,
        json={"session_id": f"sess-conduct-{uuid.uuid4().hex[:8]}", "reason": "boundary_concern", "notes": "Test report"},
    )
    assert conduct_res.status_code == 200

    with client.stream("GET", "/api/v1/peer/stream", headers=mem_hdr) as stream_resp:
        assert stream_resp.status_code == 200
        first_line = next(line for line in stream_resp.iter_lines() if line)
        assert '"connected"' in first_line

    # 4. Supervisor JWT allowed on supervisor routes, rejected on safety & admin routes
    sup_hdr = {"Authorization": f"Bearer {sup_jwt}"}
    assert client.get("/api/v1/operations/supervisor/listeners", headers=sup_hdr).status_code == 200
    assert client.get("/api/v1/operations/supervisor/training-records", headers=sup_hdr).status_code == 200
    assert client.get("/api/v1/operations/supervisor/conduct-reports", headers=sup_hdr).status_code == 200
    assert client.get("/api/v1/operations/safety/cases", headers=sup_hdr).status_code == 403
    assert client.get("/api/v1/admin/roles", headers=sup_hdr).status_code == 403

    # 5. Safety JWT allowed on safety routes, rejected on supervisor & admin routes
    safety_hdr = {"Authorization": f"Bearer {safety_jwt}"}
    assert client.get("/api/v1/operations/safety/cases", headers=safety_hdr).status_code == 200
    assert client.get("/api/v1/operations/safety/followups", headers=safety_hdr).status_code == 200
    assert client.get("/api/v1/operations/supervisor/listeners", headers=safety_hdr).status_code == 403
    assert client.get("/api/v1/admin/roles", headers=safety_hdr).status_code == 403

    # 6. Admin JWT allowed on admin, supervisor, and safety routes
    admin_hdr = {"Authorization": f"Bearer {admin_jwt}"}
    assert client.get("/api/v1/admin/roles", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/admin/kms/keys", headers=admin_hdr).status_code == 200
    assert client.post("/api/v1/admin/kms/rotate", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/admin/audit-events", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/operations/supervisor/listeners", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/operations/safety/cases", headers=admin_hdr).status_code == 200


def test_orchestration_checkpoint_upsert_handles_concurrent_insert_race(client, monkeypatch):
    """Verify PUT /api/v1/orchestration/checkpoints/{thread_id} recovers from IntegrityError insert race."""
    from app.models.wellbeing import AgentCheckpoint
    from tests.conftest import AsyncSessionWrapper, TestSessionLocal

    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "INTERNAL_SERVICE_KEY", None)

    tid = f"sess-race-{uuid.uuid4().hex[:10]}"
    race_triggered = {"done": False}
    orig_commit = AsyncSessionWrapper.commit

    async def racing_commit(self):
        if not race_triggered["done"]:
            race_triggered["done"] = True
            # Simulate a concurrent worker inserting the same thread_id between SELECT and COMMIT
            other = TestSessionLocal()
            try:
                now = datetime.now(timezone.utc)
                other.add(
                    AgentCheckpoint(
                        thread_id=tid,
                        member_id="usr-demo-member-01",
                        state_json={"turn": 1, "from": "racer"},
                        saga_status="AWAITING_HUMAN_ACCEPTANCE",
                        active_node="human_handoff",
                        active_tier=2,
                        created_at=now,
                        updated_at=now,
                    )
                )
                other.commit()
            finally:
                other.close()
        return await orig_commit(self)

    monkeypatch.setattr(AsyncSessionWrapper, "commit", racing_commit)

    res1 = client.put(
        f"/api/v1/orchestration/checkpoints/{tid}",
        json={
            "member_id": "usr-demo-member-01",
            "state_json": {"turn": 2, "from": "winner"},
            "saga_status": "CONNECTED",
            "active_node": "peer_match",
            "active_tier": 2,
        },
    )
    assert res1.status_code == 200
    assert race_triggered["done"] is True
    assert res1.json()["thread_id"] == tid
    assert res1.json()["saga_status"] == "CONNECTED"
    assert res1.json()["active_node"] == "peer_match"

    # Subsequent duplicate PUT also succeeds cleanly
    res2 = client.put(
        f"/api/v1/orchestration/checkpoints/{tid}",
        json={
            "member_id": "usr-demo-member-01",
            "state_json": {"turn": 3, "from": "followup"},
            "saga_status": "COMPLETED",
            "active_node": "closure",
            "active_tier": 2,
        },
    )
    assert res2.status_code == 200
    assert res2.json()["saga_status"] == "COMPLETED"

    fetched = client.get(f"/api/v1/orchestration/checkpoints/{tid}")
    assert fetched.status_code == 200
    assert fetched.json()["found"] is True
    assert fetched.json()["state_json"] == {"turn": 3, "from": "followup"}
    assert fetched.json()["saga_status"] == "COMPLETED"
