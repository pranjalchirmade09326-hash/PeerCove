"""
In-process real-time pub/sub event bus for Member Sanctuary live updates.
Emits Server-Sent Events whenever moods, goals, intakes, companion chats,
or peer listener sessions are persisted in PostgreSQL.
"""
import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, Set


class MemberEventBus:
    """Lightweight async fan-out bus keyed by member user_id."""

    def __init__(self) -> None:
        self._subscribers: Dict[str, Set[asyncio.Queue]] = {}

    def subscribe(self, user_id: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=64)
        self._subscribers.setdefault(user_id, set()).add(queue)
        return queue

    def unsubscribe(self, user_id: str, queue: asyncio.Queue) -> None:
        subs = self._subscribers.get(user_id)
        if not subs:
            return
        subs.discard(queue)
        if not subs:
            self._subscribers.pop(user_id, None)

    def publish(self, user_id: str, event_type: str, data: Any = None) -> None:
        if not user_id:
            return
        subs = self._subscribers.get(user_id)
        if not subs:
            return
        payload = {
            "type": event_type,
            "userId": user_id,
            "data": data or {},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        for q in list(subs):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                pass


member_event_bus = MemberEventBus()


class OrchestrationEventBus:
    """Global async fan-out bus for Workflow C multi-agent & MCP live telemetry."""

    def __init__(self) -> None:
        self._subscribers: Set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=128)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    def publish(self, event_type: str, data: Any = None) -> None:
        if not self._subscribers:
            return
        payload = {
            "type": event_type,
            "data": data or {},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        for q in list(self._subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                pass


orchestration_event_bus = OrchestrationEventBus()
peer_queue_event_bus = OrchestrationEventBus()
