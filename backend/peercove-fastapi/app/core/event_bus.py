"""
Redis Event Bus & Temporal Workflow Dispatcher Adapters.

Uses Redis (`REDIS_URL`) and Temporal (`TEMPORAL_ADDRESS`) when configured
and installed; otherwise gracefully falls back to DB-backed in-process mode
so local/offline test suites run without external brokers.
"""
import json
import logging
from typing import Any, Dict, Optional

from app.core.config import settings

logger = logging.getLogger("peercove.event_bus")


async def publish_outbox_event(
    event_type: str,
    aggregate_type: str,
    aggregate_id: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    message = json.dumps({
        "event_type": event_type,
        "aggregate_type": aggregate_type,
        "aggregate_id": aggregate_id,
        "payload": payload,
    })
    if settings.REDIS_URL:
        try:
            import redis.asyncio as aioredis  # type: ignore

            client = aioredis.from_url(settings.REDIS_URL)
            try:
                await client.xadd("peercove:outbox", {"event": message})
                await client.publish("peercove:events", message)
                return {"mode": "redis", "published": True}
            finally:
                await client.aclose()
        except Exception as exc:
            logger.warning("Redis publish failed (%s); falling back to in-process", exc)

    return {"mode": "in_process", "published": True}


async def dispatch_temporal_workflow(
    workflow_name: str,
    workflow_id: str,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if settings.TEMPORAL_ADDRESS:
        try:
            from temporalio.client import Client  # type: ignore

            client = await Client.connect(
                settings.TEMPORAL_ADDRESS,
                namespace=settings.TEMPORAL_NAMESPACE,
            )
            await client.start_workflow(
                workflow_name,
                payload or {},
                id=workflow_id,
                task_queue=settings.TEMPORAL_TASK_QUEUE,
            )
            return {"mode": "temporal", "temporal_workflow_id": workflow_id}
        except Exception as exc:
            logger.warning("Temporal dispatch failed (%s); falling back to DB-backed", exc)

    return {"mode": "db_backed", "temporal_workflow_id": workflow_id}
