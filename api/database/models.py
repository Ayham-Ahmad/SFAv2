import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, JSON, Float, Text
from sqlalchemy.types import TypeDecorator
from sqlalchemy.orm import relationship

from .database import Base


class UTCDateTime(TypeDecorator):
    """DateTime that reattaches UTC tzinfo on read.

    SQLite (via the default DateTime column) stores datetimes without a
    timezone marker, so aware UTC values come back naive. Reattaching the
    timezone on read keeps server-side comparisons consistent and makes
    pydantic serialize timestamps with a UTC offset, so clients can convert
    to their local time correctly.
    """

    impl = DateTime
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

class User(Base):
    __tablename__ = "users"

    user_id = Column(Integer, primary_key=True, index=True)
    modify_key = Column(String, unique=True, index=True, default=lambda: str(uuid.uuid4()))
    username = Column(String, unique=True, index=True)
    email = Column(String, unique=True, index=True)
    hashed_password = Column(String)
    role = Column(String)
    ui_prefs = Column(JSON, default=dict)
    avatar = Column(String, nullable=True)
    
    is_active = Column(Boolean, default=True)
    last_login = Column(UTCDateTime, nullable=True)
    reset_token = Column(String, nullable=True)
    reset_token_expires = Column(UTCDateTime, nullable=True)
    user_created_at = Column(UTCDateTime, default=lambda: datetime.now(timezone.utc))
    chat_cleared_at = Column(UTCDateTime, nullable=True)

    company_id = Column(Integer, ForeignKey("companies.company_id"))

    user_company = relationship("Company", back_populates="managers")
    active_sessions = relationship("Session", back_populates="user_session")
    modifications = relationship("Modification", back_populates="actor")
    generated_graphs = relationship("GeneratedGraphs", back_populates="user")

class Company(Base):
    __tablename__ = "companies"

    company_id = Column(Integer, primary_key=True, index=True)
    modify_key = Column(String, unique=True, index=True, default=lambda: str(uuid.uuid4()))
    company_name = Column(String, unique=True, index=True)
    plan = Column(String, default="free")
    settings = Column(JSON, default=dict)
    logo = Column(String, nullable=True)
    databases_count = Column(Integer, default=0)
    total_tables_count = Column(Integer, default=0)
    total_storage_mb = Column(Float, default=0)
    managers_count = Column(Integer, default=0)
    company_created_at = Column(UTCDateTime, default=lambda: datetime.now(timezone.utc))

    managers = relationship("User", back_populates="user_company")
    tents = relationship("TentDatabase", back_populates="db_company")

class TentDatabase(Base):
    __tablename__ = "tents"

    db_id = Column(Integer, primary_key=True, index=True)
    modify_key = Column(String, unique=True, index=True, default=lambda: str(uuid.uuid4()))
    db_name = Column(String, index=True) 
    db_type = Column(String)

    connection_config = Column(JSON, nullable=True)
    cached_schema = Column(JSON, nullable=True, default=list) 
    last_synced = Column(UTCDateTime, nullable=True)
    is_connected = Column(Boolean, default=False)
    last_ping = Column(UTCDateTime, nullable=True)
    is_active = Column(Boolean, default=True)
    db_created_at = Column(UTCDateTime, default=lambda: datetime.now(timezone.utc))
    # Background file-import lifecycle for CSV tents: "" | "converting" | "ready" | "error"
    db_status = Column(String, default="")

    company_id = Column(Integer, ForeignKey("companies.company_id"))
    db_company = relationship("Company", back_populates="tents")

class Session(Base):
    __tablename__ = "sessions"

    session_id = Column(Integer, primary_key=True, index=True)
    is_active = Column(Boolean, default=True)
    stop_requested = Column(Boolean, default=False)
    session_created_at = Column(UTCDateTime, default=lambda: datetime.now(timezone.utc))
    session_ended_at = Column(UTCDateTime, nullable=True)

    user_id = Column(Integer, ForeignKey("users.user_id"))
    user_session = relationship("User", back_populates="active_sessions")
    interactions = relationship("Interaction", back_populates="session")
    graphs = relationship("GeneratedGraphs", back_populates="session")

class Interaction(Base):
    __tablename__ = "interactions"

    interaction_id = Column(Integer, primary_key=True, index=True)
    interaction_content = Column(JSON, nullable=True)
    agent_steps = Column(JSON, nullable=True)
    
    model_used = Column(JSON, nullable=True)
    status = Column(String, default="pending")
    user_feedback = Column(Boolean, nullable=True)
    
    response_time = Column(Float, nullable=True)
    api_call_count = Column(Integer, nullable=True)
    memory_usage = Column(Float, nullable=True)
    created_at = Column(UTCDateTime, default=lambda: datetime.now(timezone.utc))

    session_id = Column(Integer, ForeignKey("sessions.session_id"))
    session = relationship("Session", back_populates="interactions")

class Modification(Base):
    __tablename__ = "modifications"

    modify_id = Column(Integer, primary_key=True, index=True)
    modify_key = Column(String, index=True)
    table_name = Column(String)
    action_type = Column(String) 
    previous_value = Column(JSON, nullable=True)
    snapshot = Column(JSON, nullable=True)
    is_last_modified = Column(Boolean, default=True)
    modified_at = Column(UTCDateTime, default=lambda: datetime.now(timezone.utc))

    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=True, index=True)
    actor = relationship("User", back_populates="modifications")
    
class GeneratedGraphs(Base):
    __tablename__ = "generated_graphs"
    
    graph_id = Column(Integer, primary_key=True, index=True)
    graph_config = Column(JSON, nullable=False)

    tent_id         = Column(Integer,              nullable=True)
    tables          = Column(JSON,                 nullable=True)
    columns         = Column(JSON,                 nullable=True)
    source_type     = Column(String(20),           nullable=True)
    source_query    = Column(Text,                 nullable=True)
    source_expression = Column(Text,               nullable=True)

    created_at = Column(UTCDateTime, default=lambda: datetime.now(timezone.utc))
    
    user_id    = Column(Integer, ForeignKey("users.user_id"),        index=True)
    session_id = Column(Integer, ForeignKey("sessions.session_id"),  index=True, nullable=True)

    user    = relationship("User",    back_populates="generated_graphs")
    session = relationship("Session", back_populates="graphs")


class ModelConfig(Base):
    __tablename__ = "model_configs"

    model_config_id = Column(Integer, primary_key=True, index=True)
    model_id = Column(String, unique=True, index=True)
    display_name = Column(String)
    provider = Column(String, default="groq")
    input_price = Column(Float, default=0.0)
    output_price = Column(Float, default=0.0)
    # DeepSeek cache-hit price ($/1M input tokens). NULL/0 for rows without a
    # cache price -> cache-hit tokens are billed at ``input_price``.
    input_price_cache_hit = Column(Float, nullable=True)
    context_window = Column(Integer, default=0)
    plans = Column(JSON, default=list)
    active = Column(Boolean, default=True)
    role = Column(String, default="")
    is_intent_model = Column(Boolean, default=False)
    thinking_enabled = Column(Boolean, default=False)
    added_at = Column(UTCDateTime, default=lambda: datetime.now(timezone.utc))
    total_tokens_used = Column(Integer, default=0)
    total_api_calls = Column(Integer, default=0)
    rating = Column(Float, default=0.0)


class SystemNotification(Base):
    __tablename__ = "system_notifications"

    notification_id = Column(Integer, primary_key=True, index=True)
    message = Column(String, nullable=False)
    level = Column(String, default="warning")
    source = Column(String, nullable=True)
    details = Column(Text, nullable=True)
    entity_id = Column(Integer, nullable=True)
    created_at = Column(UTCDateTime, default=lambda: datetime.now(timezone.utc))
    read = Column(Boolean, default=False)
    # Notification routing (feature: contact + messaging + announcements).
    # "all"  → every user's bell + super-admin dashboard (system events, announcements)
    # "admin"→ super-admin dashboard only, private (contact messages)
    # "user" → a single recipient's bell (replies / read receipts)
    scope = Column(String, default="all")
    recipient_id = Column(Integer, nullable=True)
    thread_id = Column(String, nullable=True)
    read_at = Column(UTCDateTime, nullable=True)


class NotificationRead(Base):
    __tablename__ = "notification_reads"

    id = Column(Integer, primary_key=True, index=True)
    notification_id = Column(Integer, index=True)
    user_id = Column(Integer, index=True)
    read_at = Column(UTCDateTime, default=lambda: datetime.now(timezone.utc))
    # True = the user dismissed it from their bell window ("clear all").
    # Reading (mark-read / mark-all-read) keeps it visible; dismissing hides it.
    dismissed = Column(Boolean, default=False)