from __future__ import annotations

import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import asyncpg


class FakeRecord(dict):
    """Dict subclass mimicking asyncpg.Record attribute/key access."""


@dataclass
class FakeIamDatabase:
    users: dict[str, dict[str, Any]] = field(default_factory=dict)
    sessions: dict[str, dict[str, Any]] = field(default_factory=dict)
    accounts: dict[str, dict[str, Any]] = field(default_factory=dict)
    jwks: dict[str, dict[str, Any]] = field(default_factory=dict)
    executed_queries: list[str] = field(default_factory=list)
    fail_health: bool = False

    def _assert_iam_qualified(self, query: str) -> None:
        normalized = " ".join(query.split())
        if normalized == "SELECT 1":
            return
        # Ensure all IAM table queries explicitly reference the iam schema.
        for bare in ('FROM "user"', 'INTO "user"', 'UPDATE "user"', "FROM session", "INTO session", "UPDATE session", "FROM account", "INTO account", "FROM jwks", "INTO jwks"):
            if bare in normalized:
                raise AssertionError(f"Unqualified IAM query detected (missing iam. prefix): {normalized}")

    def execute_sync(self, query: str, *args: Any) -> str:
        self._assert_iam_qualified(query)
        self.executed_queries.append(query)
        q = " ".join(query.split())

        if q.startswith('INSERT INTO iam."user"'):
            user_id, name, email, now, role = args[0], args[1], args[2], args[3], args[4] if len(args) > 4 else "member"
            if user_id in self.users:
                raise asyncpg.UniqueViolationError("duplicate key value violates unique constraint \"user_pkey\"")
            if any(u["email"] == email for u in self.users.values()):
                raise asyncpg.UniqueViolationError("duplicate key value violates unique constraint \"user_email_key\"")
            email_verified = "VALUES ($1,$2,$3,true," in q
            self.users[user_id] = {
                "id": user_id,
                "name": name,
                "email": email,
                "emailVerified": email_verified,
                "image": None,
                "createdAt": now,
                "updatedAt": now,
                "role": role,
                "banned": False,
                "banReason": None,
                "banExpires": None,
            }
            return "INSERT 0 1"

        if q.startswith('UPDATE iam."user" SET email=$2'):
            user_id, email, role, name, now = args
            if user_id in self.users:
                self.users[user_id].update(
                    {
                        "email": email,
                        "role": role,
                        "name": name,
                        "emailVerified": True,
                        "banned": False,
                        "banReason": None,
                        "banExpires": None,
                        "updatedAt": now,
                    }
                )
            return "UPDATE 1"

        if q.startswith('UPDATE iam."user" SET name = $1, role = $2, "updatedAt" = $3 WHERE id = $4'):
            name, role, now, user_id = args
            if user_id in self.users:
                self.users[user_id].update({"name": name, "role": role, "updatedAt": now})
            return "UPDATE 1"

        if q.startswith("INSERT INTO iam.account"):
            acc_id, account_id = args[0], args[1]
            if len(args) == 4:
                # seed.py: ($1, $2, 'credential', $2, $3, $4, $4)
                user_id, password, now = args[1], args[2], args[3]
            else:
                user_id, password, now = args[2], args[3], args[4]
            self.accounts[acc_id] = {
                "id": acc_id,
                "accountId": account_id,
                "providerId": "credential",
                "userId": user_id,
                "password": password,
                "createdAt": now,
                "updatedAt": now,
            }
            return "INSERT 0 1"

        if q.startswith("INSERT INTO iam.session"):
            sid, expires_at, token, now, ip_addr, user_agent, user_id = args
            self.sessions[sid] = {
                "id": sid,
                "expiresAt": expires_at,
                "token": token,
                "createdAt": now,
                "updatedAt": now,
                "ipAddress": ip_addr,
                "userAgent": user_agent,
                "userId": user_id,
            }
            return "INSERT 0 1"

        if q.startswith('UPDATE iam.session SET "expiresAt" = $1, "updatedAt" = $2 WHERE id = $3'):
            expires_at, now, sid = args
            if sid in self.sessions:
                self.sessions[sid]["expiresAt"] = expires_at
                self.sessions[sid]["updatedAt"] = now
            return "UPDATE 1"

        if q.startswith("DELETE FROM iam.session WHERE token = $1"):
            token = args[0]
            to_del = [sid for sid, s in self.sessions.items() if s["token"] == token]
            for sid in to_del:
                del self.sessions[sid]
            return f"DELETE {len(to_del)}"

        if q.startswith("INSERT INTO iam.jwks"):
            kid, pub, priv, created_at, alg, crv = args
            self.jwks[kid] = {
                "id": kid,
                "publicKey": pub,
                "privateKey": priv,
                "createdAt": created_at,
                "expiresAt": None,
                "alg": alg,
                "crv": crv,
            }
            return "INSERT 0 1"

        if "CREATE SCHEMA IF NOT EXISTS iam" in q:
            return "CREATE TABLE"

        raise NotImplementedError(f"Unhandled execute SQL in FakeIamDatabase: {q}")

    def fetch_sync(self, query: str, *args: Any) -> list[FakeRecord]:
        self._assert_iam_qualified(query)
        self.executed_queries.append(query)
        q = " ".join(query.split())

        if q.startswith('SELECT id, "privateKey" FROM iam.jwks'):
            rows = sorted(self.jwks.values(), key=lambda r: r["createdAt"], reverse=True)
            return [FakeRecord({"id": r["id"], "privateKey": r["privateKey"]}) for r in rows]

        if q.startswith('SELECT id, "publicKey" FROM iam.jwks'):
            rows = sorted(self.jwks.values(), key=lambda r: r["createdAt"], reverse=True)
            return [FakeRecord({"id": r["id"], "publicKey": r["publicKey"]}) for r in rows]

        raise NotImplementedError(f"Unhandled fetch SQL in FakeIamDatabase: {q}")

    def fetchrow_sync(self, query: str, *args: Any) -> FakeRecord | None:
        self._assert_iam_qualified(query)
        self.executed_queries.append(query)
        q = " ".join(query.split())

        if q == 'SELECT * FROM iam."user" WHERE id = $1':
            u = self.users.get(args[0])
            return FakeRecord(u) if u else None

        if q == 'SELECT * FROM iam."user" WHERE email = $1':
            for u in self.users.values():
                if u["email"] == args[0]:
                    return FakeRecord(u)
            return None

        if q.startswith('SELECT * FROM iam."user" WHERE id = $1 OR email = $2'):
            uid, email = args[0], args[1]
            if uid in self.users:
                return FakeRecord(self.users[uid])
            for u in self.users.values():
                if u["email"] == email:
                    return FakeRecord(u)
            return None

        if q.startswith('SELECT id FROM iam."user" WHERE id = $1 OR email = $2'):
            uid, email = args[0], args[1]
            if uid in self.users:
                return FakeRecord({"id": uid})
            for u in self.users.values():
                if u["email"] == email:
                    return FakeRecord({"id": u["id"]})
            return None

        if q.startswith('SELECT u.*, a.password FROM iam."user" u JOIN iam.account a'):
            email = args[0]
            for u in self.users.values():
                if u["email"] == email:
                    for a in self.accounts.values():
                        if a["userId"] == u["id"] and a["providerId"] == "credential":
                            return FakeRecord({**u, "password": a["password"]})
            return None

        if q.startswith('SELECT s.id AS sid, s.token, s."expiresAt"'):
            token = args[0]
            for s in self.sessions.values():
                if s["token"] == token:
                    u = self.users.get(s["userId"])
                    if u is None:
                        return None
                    return FakeRecord(
                        {
                            **u,
                            "sid": s["id"],
                            "token": s["token"],
                            "expiresAt": s["expiresAt"],
                            "s_created": s["createdAt"],
                            "s_updated": s["updatedAt"],
                            "ipAddress": s["ipAddress"],
                            "userAgent": s["userAgent"],
                        }
                    )
            return None

        raise NotImplementedError(f"Unhandled fetchrow SQL in FakeIamDatabase: {q}")

    def fetchval_sync(self, query: str, *args: Any) -> Any:
        self._assert_iam_qualified(query)
        self.executed_queries.append(query)
        q = " ".join(query.split())

        if q == "SELECT 1":
            if self.fail_health:
                raise RuntimeError("Database unreachable")
            return 1

        if q == 'SELECT 1 FROM iam."user" WHERE email = $1':
            return 1 if any(u["email"] == args[0] for u in self.users.values()) else None

        raise NotImplementedError(f"Unhandled fetchval SQL in FakeIamDatabase: {q}")


class FakeConnection:
    def __init__(self, db: FakeIamDatabase) -> None:
        self._db = db

    @asynccontextmanager
    async def transaction(self):
        yield

    async def execute(self, query: str, *args: Any) -> str:
        return self._db.execute_sync(query, *args)

    async def fetch(self, query: str, *args: Any) -> list[FakeRecord]:
        return self._db.fetch_sync(query, *args)

    async def fetchrow(self, query: str, *args: Any) -> FakeRecord | None:
        return self._db.fetchrow_sync(query, *args)

    async def fetchval(self, query: str, *args: Any) -> Any:
        return self._db.fetchval_sync(query, *args)


class FakePool:
    def __init__(self, db: FakeIamDatabase | None = None) -> None:
        self.db = db or FakeIamDatabase()

    @asynccontextmanager
    async def acquire(self):
        yield FakeConnection(self.db)

    async def execute(self, query: str, *args: Any) -> str:
        return self.db.execute_sync(query, *args)

    async def fetch(self, query: str, *args: Any) -> list[FakeRecord]:
        return self.db.fetch_sync(query, *args)

    async def fetchrow(self, query: str, *args: Any) -> FakeRecord | None:
        return self.db.fetchrow_sync(query, *args)

    async def fetchval(self, query: str, *args: Any) -> Any:
        return self.db.fetchval_sync(query, *args)

    async def close(self) -> None:
        return None
