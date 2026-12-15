import os

import pytest

# Set baseline test environment before importing app modules.
os.environ.setdefault("NODE_ENV", "development")
os.environ.setdefault("DATABASE_URL", "postgresql://peercove:test@localhost:5432/peercove")
os.environ.setdefault("BETTER_AUTH_URL", "http://localhost:5001")
os.environ.setdefault("BETTER_AUTH_SECRET", "test-only-secret-key-at-least-32-bytes-long")
os.environ.setdefault("JWT_ISSUER", "http://localhost:5001")
os.environ.setdefault("JWT_AUDIENCE", "peercove-api")
os.environ.setdefault("TRUSTED_ORIGINS", "http://localhost:4000")
os.environ.setdefault("SEED_PEERCOVE_API", "false")

from app import db, keys  # noqa: E402
from app.config import get_settings  # noqa: E402
from tests.fakes import FakePool  # noqa: E402


@pytest.fixture
def fake_pool(monkeypatch) -> FakePool:
    monkeypatch.setenv("NODE_ENV", "development")
    monkeypatch.setenv("DATABASE_URL", "postgresql://peercove:test@localhost:5432/peercove")
    monkeypatch.setenv("BETTER_AUTH_URL", "http://localhost:5001")
    monkeypatch.setenv("BETTER_AUTH_SECRET", "test-only-secret-key-at-least-32-bytes-long")
    monkeypatch.setenv("JWT_ISSUER", "http://localhost:5001")
    monkeypatch.setenv("JWT_AUDIENCE", "peercove-api")
    monkeypatch.setenv("SEED_PEERCOVE_API", "false")
    get_settings.cache_clear()
    keys._cache.clear()

    pool = FakePool()
    monkeypatch.setattr(db, "_pool", pool)
    monkeypatch.setattr("app.main.pool", lambda: pool)
    monkeypatch.setattr("app.keys.pool", lambda: pool)
    monkeypatch.setattr("app.seed.pool", lambda: pool)
    return pool
