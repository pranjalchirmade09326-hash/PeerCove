"""
Shared User State Bus (PHA Cross-Agent Synchronization Layer).

Synchronizes daily wellbeing and physiological-proxy flags across PeerCove's
7 specialized agents (safety_sentinel, intake, pathway, companion, peer_matcher,
coordination, followup) without leaking raw clinical/PII data.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class UserStateBus(BaseModel):
    """Versioned per-member/session cross-agent state bus."""

    member_id: str
    session_id: str
    version: int = 1
    updated_at: float = Field(default_factory=time.time)

    # Cross-agent wellbeing & stress flags
    acute_stress_flag: bool = False
    sleep_debt_flag: bool = False
    distress_level: int = Field(default=3, ge=1, le=10)
    active_tier: int = Field(default=1, ge=1, le=3)
    preferred_language: str = "en"
    preferred_grounding: Optional[str] = None

    # Quantitative DS metrics (computed by Sandboxed Python Runner, never LLM-guessed)
    mood_avg_7d: Optional[float] = None
    mood_avg_28d: Optional[float] = None
    mood_z_score: Optional[float] = None
    wellbeing_trend: Literal["improving", "stable", "declining", "insufficient_data"] = (
        "insufficient_data"
    )
    active_concerns: List[str] = Field(default_factory=list)

    def apply_updates(self, updates: Dict[str, Any]) -> "UserStateBus":
        """Applies partial flag updates and bumps the bus version."""
        data = self.model_dump()
        for key, value in updates.items():
            if key in data and value is not None:
                data[key] = value
        data["version"] = self.version + 1
        data["updated_at"] = time.time()
        return UserStateBus(**data)


class InMemoryStateBusStore:
    """Thread-safe store for Shared User State Bus instances keyed by member/session."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buses: Dict[str, UserStateBus] = {}

    @staticmethod
    def _key(member_id: str, session_id: str) -> str:
        return f"{member_id or 'anon'}::{session_id or 'default'}"

    def get_or_create(self, member_id: str, session_id: str) -> UserStateBus:
        key = self._key(member_id, session_id)
        with self._lock:
            bus = self._buses.get(key)
            if bus is None:
                bus = UserStateBus(
                    member_id=member_id or "anon-member",
                    session_id=session_id or "default-session",
                )
                self._buses[key] = bus
            return bus

    def update(
        self, member_id: str, session_id: str, updates: Dict[str, Any]
    ) -> UserStateBus:
        key = self._key(member_id, session_id)
        with self._lock:
            current = self._buses.get(key) or UserStateBus(
                member_id=member_id or "anon-member",
                session_id=session_id or "default-session",
            )
            updated = current.apply_updates(updates)
            self._buses[key] = updated
            return updated

    def clear(self) -> None:
        with self._lock:
            self._buses.clear()


# Singleton Shared User State Bus store for the PeerCove Multi-Agent Engine
state_bus_store = InMemoryStateBusStore()
