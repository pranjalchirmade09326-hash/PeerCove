from sqlalchemy import Column, String, Text, DateTime, ForeignKey, Numeric, Date, LargeBinary, Integer, Boolean, JSON
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from datetime import datetime, date
import uuid
from app.core.database import Base

class MoodEntry(Base):
    __tablename__ = "mood_entries"
    __table_args__ = {"schema": "wellbeing"}
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    member_id = Column(Text, ForeignKey("app_principals.user_id"), nullable=False)
    mood_code = Column(Text, nullable=False)
    scale_code = Column(Text, nullable=True)
    scale_value = Column(Numeric(6, 2), nullable=True)
    note_ciphertext = Column(LargeBinary, nullable=True)
    key_version = Column(Text, nullable=True)
    source_type = Column(Text, default="member", nullable=False)
    recorded_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

class JournalEntry(Base):
    __tablename__ = "journal_entries"
    __table_args__ = {"schema": "wellbeing"}
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    member_id = Column(Text, ForeignKey("app_principals.user_id"), nullable=False)
    title_ciphertext = Column(LargeBinary, nullable=True)
    body_ciphertext = Column(LargeBinary, nullable=False)
    key_version = Column(Text, nullable=False)
    visibility = Column(Text, default="private", nullable=False)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    deleted_at = Column(DateTime(timezone=True), nullable=True)

class WellbeingGoal(Base):
    __tablename__ = "wellbeing_goals"
    __table_args__ = {"schema": "wellbeing"}
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    member_id = Column(Text, ForeignKey("app_principals.user_id"), nullable=False)
    goal_ciphertext = Column(LargeBinary, nullable=False)
    key_version = Column(Text, nullable=False)
    source_type = Column(Text, default="member", nullable=False)
    status = Column(Text, default="active", nullable=False)
    target_date = Column(Date, nullable=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    closed_at = Column(DateTime(timezone=True), nullable=True)

    checkins = relationship("GoalCheckin", back_populates="goal")

class GoalCheckin(Base):
    __tablename__ = "goal_checkins"
    __table_args__ = {"schema": "wellbeing"}
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    goal_id = Column(UUID(as_uuid=True), ForeignKey("wellbeing.wellbeing_goals.id"), nullable=False)
    checkin_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    status = Column(Text, nullable=False)
    note_ciphertext = Column(LargeBinary, nullable=True)
    key_version = Column(Text, nullable=True)

    goal = relationship("WellbeingGoal", back_populates="checkins")

class WellbeingSession(Base):
    __tablename__ = "wellbeing_sessions"
    __table_args__ = {"schema": "wellbeing"}
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    member_id = Column(Text, ForeignKey("app_principals.user_id"), nullable=False)
    session_type = Column(Text, nullable=False)
    status = Column(Text, default="in_progress", nullable=False)
    started_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)

class WellbeingReflection(Base):
    __tablename__ = "wellbeing_reflections"
    __table_args__ = {"schema": "wellbeing"}
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    member_id = Column(Text, ForeignKey("app_principals.user_id"), nullable=False)
    prompt_code = Column(Text, nullable=False)
    body_ciphertext = Column(LargeBinary, nullable=False)
    key_version = Column(Text, nullable=False)
    completed_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class CompanionThread(Base):
    __tablename__ = "companion_threads"
    __table_args__ = {"schema": "wellbeing"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    member_id = Column(Text, ForeignKey("app_principals.user_id"), nullable=False)
    title = Column(Text, default="Sanctuary Reflection", nullable=False)
    agent_session_id = Column(Text, nullable=True)
    active_tier = Column(Integer, default=1, nullable=False)
    is_crisis = Column(Boolean, default=False, nullable=False)
    last_message_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    messages = relationship("CompanionMessage", back_populates="thread", cascade="all, delete-orphan")


class CompanionMessage(Base):
    __tablename__ = "companion_messages"
    __table_args__ = {"schema": "wellbeing"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    thread_id = Column(UUID(as_uuid=True), ForeignKey("wellbeing.companion_threads.id", ondelete="CASCADE"), nullable=False)
    member_id = Column(Text, ForeignKey("app_principals.user_id"), nullable=False)
    role = Column(Text, nullable=False)  # "user" | "assistant"
    content_ciphertext = Column(LargeBinary, nullable=False)
    key_version = Column(Text, nullable=False)
    active_tier = Column(Integer, default=1, nullable=False)
    is_crisis = Column(Boolean, default=False, nullable=False)
    saga_status = Column(Text, nullable=True)
    matched_listener_name = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)

    thread = relationship("CompanionThread", back_populates="messages")


class AgentExecution(Base):
    __tablename__ = "agent_executions"
    __table_args__ = {"schema": "wellbeing"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(Text, nullable=False, index=True)
    member_id = Column(Text, nullable=False, index=True)
    active_node = Column(Text, default="intake", nullable=False)
    active_tier = Column(Integer, default=1, nullable=False)
    triage_score = Column(Integer, nullable=True)
    is_crisis = Column(Boolean, default=False, nullable=False)
    safety_case_id = Column(Text, nullable=True)
    sentinel_latency_ms = Column(Numeric(8, 3), nullable=True)
    match_request_id = Column(Text, nullable=True)
    matched_listener_name = Column(Text, nullable=True)
    saga_status = Column(Text, nullable=True)
    source_channel = Column(Text, default="intake_sse", nullable=False)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class McpToolInvocation(Base):
    __tablename__ = "mcp_tool_invocations"
    __table_args__ = {"schema": "wellbeing"}

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tool_name = Column(Text, nullable=False, index=True)
    suite = Column(Text, nullable=False)
    actor_id = Column(Text, default="agent-service", nullable=False)
    member_id = Column(Text, nullable=True, index=True)
    status = Column(Text, default="ok", nullable=False)
    arguments_json = Column(JSON, default=dict, nullable=False)
    result_json = Column(JSON, default=dict, nullable=False)
    latency_ms = Column(Numeric(8, 3), nullable=True)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)


class AgentCheckpoint(Base):
    __tablename__ = "agent_checkpoints"
    __table_args__ = {"schema": "wellbeing"}

    thread_id = Column(Text, primary_key=True)
    member_id = Column(Text, default="member-sanctuary", nullable=False, index=True)
    state_json = Column(JSON, default=dict, nullable=False)
    saga_status = Column(Text, nullable=True)
    active_node = Column(Text, default="intake", nullable=False)
    active_tier = Column(Integer, default=1, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    created_at = Column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
