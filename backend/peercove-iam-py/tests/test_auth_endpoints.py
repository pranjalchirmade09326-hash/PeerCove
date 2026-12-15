from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from jwt import PyJWK

from app import main
from app.config import get_settings
from app.demo_users import DEMO_USERS
from app.security import sign_cookie_value


@pytest.fixture
def client(fake_pool, monkeypatch):
    async def noop_init_pool():
        return fake_pool

    async def noop():
        return None

    monkeypatch.setattr(main, "init_pool", noop_init_pool)
    monkeypatch.setattr(main, "apply_migrations", noop)
    monkeypatch.setattr(main, "close_pool", noop)

    with TestClient(main.app) as c:
        yield c


def _verify_jwt_with_jwks(token: str, jwks_payload: dict) -> dict:
    headers = jwt.get_unverified_header(token)
    assert headers["alg"] == "EdDSA"
    kid = headers["kid"]
    matching = [k for k in jwks_payload["keys"] if k["kid"] == kid]
    assert len(matching) == 1
    jwk = PyJWK.from_dict(matching[0])
    return jwt.decode(
        token,
        jwk.key,
        algorithms=["EdDSA"],
        issuer="http://localhost:5001",
        audience="peercove-api",
        options={"require": ["exp", "iat", "iss", "aud", "sub"]},
    )


def test_health_and_root_endpoints(client, fake_pool):
    r_root = client.get("/")
    assert r_root.status_code == 200
    assert r_root.json()["service"] == "peercove-iam"

    r_live = client.get("/health/live")
    assert r_live.status_code == 200
    assert r_live.json()["status"] == "ok"

    r_ready = client.get("/health/ready")
    assert r_ready.status_code == 200
    assert r_ready.json() == {"status": "ready"}

    fake_pool.db.fail_health = True
    r_unhealthy = client.get("/health/ready")
    assert r_unhealthy.status_code == 503
    assert r_unhealthy.json() == {"status": "not_ready"}


def test_sign_up_sign_in_get_session_and_sign_out(client, fake_pool):
    # Sign up new user
    r_up = client.post(
        "/api/auth/sign-up/email",
        json={"email": "e2e-test-user@peercove.test", "password": "StrongPassword123!", "name": "E2E User"},
    )
    assert r_up.status_code == 200
    data_up = r_up.json()
    assert data_up["user"]["email"] == "e2e-test-user@peercove.test"
    assert data_up["user"]["role"] == "member"
    assert "better-auth.session_token" in client.cookies

    # Duplicate sign up returns 422 USER_ALREADY_EXISTS
    r_dup = client.post(
        "/api/auth/sign-up/email",
        json={"email": "E2E-TEST-USER@peercove.test", "password": "StrongPassword123!", "name": "Dup"},
    )
    assert r_dup.status_code == 422
    assert r_dup.json()["code"] == "USER_ALREADY_EXISTS"

    # Active session works
    r_sess = client.get("/api/auth/get-session")
    assert r_sess.status_code == 200
    sess_body = r_sess.json()
    assert sess_body["user"]["email"] == "e2e-test-user@peercove.test"
    assert sess_body["session"]["userId"] == data_up["user"]["id"]

    # Sign out clears session in DB & cookie
    r_out = client.post("/api/auth/sign-out")
    assert r_out.status_code == 200
    assert r_out.json() == {"success": True}
    assert len(fake_pool.db.sessions) == 0

    r_sess_after = client.get("/api/auth/get-session")
    assert r_sess_after.status_code == 200
    assert r_sess_after.json() is None

    # Invalid password rejected
    r_bad = client.post(
        "/api/auth/sign-in/email",
        json={"email": "e2e-test-user@peercove.test", "password": "WrongPassword!"},
    )
    assert r_bad.status_code == 401
    assert r_bad.json()["code"] == "INVALID_EMAIL_OR_PASSWORD"

    # Valid sign-in succeeds and restores session
    r_in = client.post(
        "/api/auth/sign-in/email",
        json={"email": "e2e-test-user@peercove.test", "password": "StrongPassword123!"},
    )
    assert r_in.status_code == 200
    assert r_in.json()["user"]["id"] == data_up["user"]["id"]


def test_sign_up_validation_rejects_whitespace_name(client):
    r = client.post(
        "/api/auth/sign-up/email",
        json={"email": "blankname@peercove.test", "password": "StrongPassword123!", "name": "   "},
    )
    assert r.status_code == 422


def test_banned_user_blocked_and_expired_ban_allowed(client, fake_pool):
    client.post(
        "/api/auth/sign-up/email",
        json={"email": "banned@peercove.test", "password": "StrongPassword123!", "name": "Banned User"},
    )
    user = next(iter(fake_pool.db.users.values()))
    user["banned"] = True
    user["banExpires"] = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)

    assert client.get("/api/auth/get-session").json() is None
    r_ban = client.post(
        "/api/auth/sign-in/email",
        json={"email": "banned@peercove.test", "password": "StrongPassword123!"},
    )
    assert r_ban.status_code == 403
    assert r_ban.json()["code"] == "BANNED_USER"

    # Expired ban is allowed again
    user["banExpires"] = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
    r_ok = client.post(
        "/api/auth/sign-in/email",
        json={"email": "banned@peercove.test", "password": "StrongPassword123!"},
    )
    assert r_ok.status_code == 200


def test_tampered_or_expired_session_cookie_returns_null(client, fake_pool):
    client.post(
        "/api/auth/sign-up/email",
        json={"email": "cookie@peercove.test", "password": "StrongPassword123!", "name": "Cookie User"},
    )
    # Tamper cookie
    client.cookies.set("better-auth.session_token", "tampered.signature")
    assert client.get("/api/auth/get-session").json() is None

    # Valid cookie, expired DB session
    sess = next(iter(fake_pool.db.sessions.values()))
    sess["expiresAt"] = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=5)
    signed = sign_cookie_value(sess["token"], get_settings().secret)
    client.cookies.set("better-auth.session_token", signed)
    assert client.get("/api/auth/get-session").json() is None


def test_jwks_endpoints_and_ed25519_jwt_verification(client):
    r_jwks_auth = client.get("/api/auth/jwks")
    r_jwks_wk = client.get("/.well-known/jwks.json")
    assert r_jwks_auth.status_code == 200
    assert r_jwks_wk.status_code == 200
    assert r_jwks_auth.json() == r_jwks_wk.json()

    keys_list = r_jwks_auth.json()["keys"]
    assert len(keys_list) >= 1
    assert keys_list[0]["kty"] == "OKP"
    assert keys_list[0]["crv"] == "Ed25519"
    assert keys_list[0]["alg"] == "EdDSA"
    assert keys_list[0]["use"] == "sig"
    assert keys_list[0]["kid"]

    # Unauthenticated /api/auth/token in dev returns canonical member@peercove.test JWT
    r_tok = client.get("/api/auth/token")
    assert r_tok.status_code == 200
    claims = _verify_jwt_with_jwks(r_tok.json()["token"], r_jwks_wk.json())
    assert claims["sub"] == DEMO_USERS[0].id
    assert claims["email"] == "member@peercove.test"
    assert claims["name"] == DEMO_USERS[0].name
    assert claims["role"] == "member"


def test_dev_session_handles_id_and_email_conflicts_and_verifies_jwt(client, fake_pool):
    # 1. Seed canonical member@peercove.test with usr-demo-member-01
    r1 = client.post(
        "/api/auth/dev-session",
        json={"email": "member@peercove.test", "name": "Mira Sol", "role": "member"},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["user"]["id"] == "usr-demo-member-01"

    # 2. Regression: call dev-session with explicit user_id="usr-demo-member-01" and different email ("member@peercove.local")
    # Previously crashed with UniqueViolationError on primary key!
    r2 = client.post(
        "/api/auth/dev-session",
        json={
            "user_id": "usr-demo-member-01",
            "email": "member@peercove.local",
            "name": "Mira Sol",
            "role": "member",
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["user"]["id"] == "usr-demo-member-01"
    assert d2["user"]["email"] == "member@peercove.test"

    # 3. camelCase userId alias for synthetic E2E user
    r3 = client.post(
        "/api/auth/dev-session",
        json={
            "userId": "e2e-test-listener-99",
            "email": "e2e-test-listener-99@peercove.test",
            "name": "E2E Listener",
            "role": "listener",
        },
    )
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["user"]["id"] == "e2e-test-listener-99"
    assert d3["user"]["role"] == "listener"

    jwks_payload = client.get("/.well-known/jwks.json").json()
    claims = _verify_jwt_with_jwks(d3["token"], jwks_payload)
    assert claims["sub"] == "e2e-test-listener-99"
    assert claims["role"] == "listener"

    # Cookie from dev-session works on /api/auth/token too
    r_tok = client.get("/api/auth/token")
    assert r_tok.status_code == 200
    tok_claims = _verify_jwt_with_jwks(r_tok.json()["token"], jwks_payload)
    assert tok_claims["sub"] == "e2e-test-listener-99"


def test_production_mode_blocks_dev_endpoints_and_requires_auth(client, monkeypatch):
    monkeypatch.setenv("NODE_ENV", "production")
    monkeypatch.setenv("BETTER_AUTH_URL", "https://iam.peercove.test")
    get_settings.cache_clear()

    r_dev = client.post(
        "/api/auth/dev-session",
        json={"email": "member@peercove.test", "name": "Mira Sol", "role": "member"},
    )
    assert r_dev.status_code == 404

    r_tok = client.get("/api/auth/token")
    assert r_tok.status_code == 401
