import asyncio
from unittest.mock import AsyncMock

import pytest

from app import db, seed
from app.config import get_settings
from app.demo_users import DEMO_USERS
from app.security import (
    hash_password,
    new_session_token,
    sign_cookie_value,
    unsign_cookie_value,
    verify_password,
)


def test_split_dsn_defaults_to_iam_when_schema_missing():
    dsn, schema = db.split_dsn("postgresql://user:pass@ep-pooler.neon.tech/neondb?sslmode=require")
    assert schema == "iam"
    assert dsn == "postgresql://user:pass@ep-pooler.neon.tech/neondb?sslmode=require"


def test_split_dsn_extracts_explicit_schema():
    dsn, schema = db.split_dsn("postgresql://user:pass@localhost:5433/peercove?schema=iam&sslmode=disable")
    assert schema == "iam"
    assert "schema=" not in dsn
    assert "sslmode=disable" in dsn


def test_split_dsn_supports_custom_default_schema_for_api_seed():
    dsn, schema = db.split_dsn(
        "postgresql://user:pass@ep-pooler.neon.tech/neondb?sslmode=require",
        default_schema="public",
    )
    assert schema == "public"
    assert dsn == "postgresql://user:pass@ep-pooler.neon.tech/neondb?sslmode=require"


def test_init_pool_sets_iam_search_path(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://user:pass@ep-pooler.neon.tech/neondb?sslmode=require",
    )
    get_settings.cache_clear()

    captured = {}

    async def fake_create_pool(dsn, **kwargs):
        captured["dsn"] = dsn
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(db.asyncpg, "create_pool", fake_create_pool)
    asyncio.run(db.init_pool())

    assert captured["dsn"] == "postgresql://user:pass@ep-pooler.neon.tech/neondb?sslmode=require"
    assert captured["kwargs"]["server_settings"]["search_path"] == "iam,public"


def test_password_scrypt_hashing_and_verification():
    hashed = hash_password("PeerCoveDemo123!")
    assert ":" in hashed
    assert verify_password("PeerCoveDemo123!", hashed)
    assert not verify_password("WrongPassword123!", hashed)
    assert not verify_password("PeerCoveDemo123!", "malformed-without-colon")
    # NFKC normalization check (full-width characters normalize identically)
    assert verify_password("\uff21\uff22\uff231234567", hash_password("ABC1234567"))


def test_cookie_signing_and_tamper_rejection():
    secret = "test-only-secret-key-at-least-32-bytes-long"
    token = new_session_token()
    signed = sign_cookie_value(token, secret)
    assert unsign_cookie_value(signed, secret) == token
    assert unsign_cookie_value(signed + "tamper", secret) is None
    assert unsign_cookie_value(token, secret) is None
    assert unsign_cookie_value(signed, "other-secret-at-least-32-bytes-long-123") is None


def test_seed_iam_users_is_idempotent(fake_pool):
    asyncio.run(seed.seed_iam_users())
    assert len(fake_pool.db.users) == len(DEMO_USERS)
    assert len(fake_pool.db.accounts) == len(DEMO_USERS)

    # Second run updates existing rows without creating duplicate accounts.
    asyncio.run(seed.seed_iam_users())
    assert len(fake_pool.db.users) == len(DEMO_USERS)
    assert len(fake_pool.db.accounts) == len(DEMO_USERS)


def test_seed_peercove_api_targets_public_schema(monkeypatch):
    captured = {}

    class FakeApiConn:
        def transaction(self):
            class _Tx:
                async def __aenter__(self):
                    return None

                async def __aexit__(self, *args):
                    return False

            return _Tx()

        execute = AsyncMock()
        close = AsyncMock()

    async def fake_connect(dsn, **kwargs):
        captured["dsn"] = dsn
        captured["kwargs"] = kwargs
        return FakeApiConn()

    monkeypatch.setattr(seed.asyncpg, "connect", fake_connect)
    asyncio.run(seed.seed_peercove_api("postgresql://user:pass@localhost:5433/peercove?schema=public"))

    assert captured["dsn"] == "postgresql://user:pass@localhost:5433/peercove"
    assert captured["kwargs"]["server_settings"]["search_path"] == "public"
