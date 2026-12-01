from datetime import datetime
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.realtime import member_event_bus
from app.core.security import decrypt_content, encrypt_content, get_current_user_id
from app.models.wellbeing import CompanionMessage, CompanionThread
from app.services.base import BaseService

router = APIRouter(prefix="/api/v1/companion", tags=["Companion"])


class CompanionThreadCreate(BaseModel):
    title: Optional[str] = Field(default="Sanctuary Reflection", max_length=200)
    agent_session_id: Optional[str] = None


class CompanionMessageCreate(BaseModel):
    role: str  # "user" | "assistant"
    content: str = Field(min_length=1, max_length=12000)
    active_tier: int = 1
    is_crisis: bool = False
    saga_status: Optional[str] = None
    matched_listener_name: Optional[str] = None
    agent_session_id: Optional[str] = None


class CompanionService(BaseService):
    async def list_threads(self, user_id: str, limit: int = 20) -> list[dict]:
        stmt = (
            select(CompanionThread)
            .where(CompanionThread.member_id == user_id)
            .order_by(desc(CompanionThread.last_message_at))
            .limit(max(1, min(limit, 50)))
        )
        res = await self.db.execute(stmt)
        threads = res.scalars().all()
        return [
            {
                "id": str(t.id),
                "title": t.title,
                "agent_session_id": t.agent_session_id,
                "active_tier": t.active_tier,
                "is_crisis": t.is_crisis,
                "last_message_at": t.last_message_at.isoformat(),
                "created_at": t.created_at.isoformat(),
            }
            for t in threads
        ]

    async def create_thread(self, user_id: str, payload: CompanionThreadCreate) -> dict:
        await self.ensure_principal(user_id)
        now = datetime.utcnow()
        thread = CompanionThread(
            id=uuid.uuid4(),
            member_id=user_id,
            title=(payload.title or "Sanctuary Reflection").strip() or "Sanctuary Reflection",
            agent_session_id=payload.agent_session_id,
            active_tier=1,
            is_crisis=False,
            last_message_at=now,
            created_at=now,
            updated_at=now,
        )
        self.db.add(thread)
        await self.db.commit()
        await self.db.refresh(thread)
        result = {
            "id": str(thread.id),
            "title": thread.title,
            "agent_session_id": thread.agent_session_id,
            "active_tier": thread.active_tier,
            "is_crisis": thread.is_crisis,
            "last_message_at": thread.last_message_at.isoformat(),
            "created_at": thread.created_at.isoformat(),
        }
        member_event_bus.publish(user_id, "companion_thread_created", result)
        return result

    async def list_messages(self, user_id: str, thread_id: str) -> list[dict]:
        try:
            t_uuid = uuid.UUID(str(thread_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid thread_id format")

        t_res = await self.db.execute(
            select(CompanionThread).where(
                CompanionThread.id == t_uuid,
                CompanionThread.member_id == user_id,
            )
        )
        if not t_res.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="Companion thread not found")

        stmt = (
            select(CompanionMessage)
            .where(CompanionMessage.thread_id == t_uuid, CompanionMessage.member_id == user_id)
            .order_by(CompanionMessage.created_at)
        )
        res = await self.db.execute(stmt)
        rows = res.scalars().all()
        return [
            {
                "id": str(m.id),
                "thread_id": str(m.thread_id),
                "role": m.role,
                "content": decrypt_content(m.content_ciphertext, m.key_version) or "",
                "active_tier": m.active_tier,
                "is_crisis": m.is_crisis,
                "saga_status": m.saga_status,
                "matched_listener_name": m.matched_listener_name,
                "created_at": m.created_at.isoformat(),
            }
            for m in rows
        ]

    async def add_message(
        self, user_id: str, thread_id: str, payload: CompanionMessageCreate
    ) -> dict:
        await self.ensure_principal(user_id)
        try:
            t_uuid = uuid.UUID(str(thread_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid thread_id format")

        t_res = await self.db.execute(
            select(CompanionThread).where(
                CompanionThread.id == t_uuid,
                CompanionThread.member_id == user_id,
            )
        )
        thread = t_res.scalar_one_or_none()
        now = datetime.utcnow()
        if not thread:
            title_seed = payload.content.strip().splitlines()[0][:64] if payload.role == "user" else "Sanctuary Reflection"
            thread = CompanionThread(
                id=t_uuid,
                member_id=user_id,
                title=title_seed or "Sanctuary Reflection",
                agent_session_id=payload.agent_session_id,
                active_tier=payload.active_tier,
                is_crisis=payload.is_crisis,
                last_message_at=now,
                created_at=now,
                updated_at=now,
            )
            self.db.add(thread)
            await self.db.flush()
        else:
            if thread.title == "Sanctuary Reflection" and payload.role == "user" and payload.content.strip():
                thread.title = payload.content.strip().splitlines()[0][:64]
            if payload.agent_session_id:
                thread.agent_session_id = payload.agent_session_id
            thread.active_tier = max(thread.active_tier, payload.active_tier)
            thread.is_crisis = thread.is_crisis or payload.is_crisis
            thread.last_message_at = now
            thread.updated_at = now

        ct, kv = encrypt_content(payload.content)
        msg = CompanionMessage(
            id=uuid.uuid4(),
            thread_id=t_uuid,
            member_id=user_id,
            role="user" if payload.role == "user" else "assistant",
            content_ciphertext=ct,
            key_version=kv,
            active_tier=payload.active_tier,
            is_crisis=payload.is_crisis,
            saga_status=payload.saga_status,
            matched_listener_name=payload.matched_listener_name,
            created_at=now,
        )
        self.db.add(msg)
        await self.db.commit()
        await self.db.refresh(msg)

        result = {
            "id": str(msg.id),
            "thread_id": str(msg.thread_id),
            "role": msg.role,
            "content": payload.content,
            "active_tier": msg.active_tier,
            "is_crisis": msg.is_crisis,
            "saga_status": msg.saga_status,
            "matched_listener_name": msg.matched_listener_name,
            "created_at": msg.created_at.isoformat(),
        }
        member_event_bus.publish(
            user_id,
            "companion_message",
            {"thread_id": str(msg.thread_id), "role": msg.role, "is_crisis": msg.is_crisis},
        )
        return result


def get_companion_service(db: AsyncSession = Depends(get_db)) -> CompanionService:
    return CompanionService(db)


@router.get("/threads")
async def list_companion_threads(
    limit: int = 20,
    user_id: str = Depends(get_current_user_id),
    service: CompanionService = Depends(get_companion_service),
):
    return await service.list_threads(user_id, limit=limit)


@router.post("/threads")
async def create_companion_thread(
    payload: CompanionThreadCreate,
    user_id: str = Depends(get_current_user_id),
    service: CompanionService = Depends(get_companion_service),
):
    return await service.create_thread(user_id, payload)


@router.get("/threads/{thread_id}/messages")
async def list_companion_messages(
    thread_id: str,
    user_id: str = Depends(get_current_user_id),
    service: CompanionService = Depends(get_companion_service),
):
    return await service.list_messages(user_id, thread_id)


@router.post("/threads/{thread_id}/messages")
async def create_companion_message(
    thread_id: str,
    payload: CompanionMessageCreate,
    user_id: str = Depends(get_current_user_id),
    service: CompanionService = Depends(get_companion_service),
):
    return await service.add_message(user_id, thread_id, payload)
