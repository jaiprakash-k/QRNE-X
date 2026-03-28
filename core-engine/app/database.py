"""
QRNE-X Database Module
Async SQLAlchemy engine and session management for PostgreSQL + TimescaleDB.
"""

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import (
    Column, String, Boolean, DateTime, Integer, Float, Enum as SAEnum,
    ForeignKey, text, JSON, ARRAY
)
from sqlalchemy.dialects.postgresql import UUID, INET, JSONB, ENUM as PG_ENUM
import uuid
from datetime import datetime

from app.config import get_settings


# ================================================================
# Engine & Session Factory
# ================================================================

settings = get_settings()

engine = create_async_engine(
    settings.database_url,
    echo=(settings.log_level == "DEBUG"),
    pool_size=20,
    max_overflow=10,
    pool_pre_ping=True,
    pool_recycle=300,
)

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncSession:
    """FastAPI dependency — yields an async database session."""
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


# ================================================================
# ORM Models
# ================================================================

class Base(DeclarativeBase):
    pass


class UserORM(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), unique=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    role = Column(PG_ENUM('admin', 'operator', 'viewer', name='user_role', create_type=False), nullable=False, default="viewer")
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class SessionORM(Base):
    __tablename__ = "sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    jwt_jti = Column(String(255), unique=True, nullable=False)
    config_snapshot = Column(JSONB, nullable=False)
    status = Column(PG_ENUM('active', 'degraded', 'closed', 'suspended', name='session_status', create_type=False), nullable=False, default="active")
    quantum_mode = Column(PG_ENUM('mock', 'sim', 'hardware', name='quantum_mode', create_type=False), nullable=False)
    fallback_streak = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    expires_at = Column(DateTime(timezone=True), nullable=False)
    closed_at = Column(DateTime(timezone=True))
    ip_address = Column(INET, nullable=False)


class RoutingEventORM(Base):
    __tablename__ = "routing_events"

    event_id = Column(UUID(as_uuid=True), nullable=False, default=uuid.uuid4, primary_key=True)
    event_time = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    session_id = Column(UUID(as_uuid=True), ForeignKey("sessions.id"), nullable=False)
    input_port = Column(Integer, nullable=False)
    output_port = Column(Integer, nullable=False)
    isolation_db = Column(Float, nullable=False)
    loss_db = Column(Float, nullable=False)
    confidence = Column(Float, nullable=False)
    mode = Column(PG_ENUM('hybrid', 'fallback', 'rule_based', name='routing_mode', create_type=False), nullable=False)
    latency_ms = Column(Float, nullable=False)
    sigma_real = Column(ARRAY(Float), nullable=False)
    sigma_imag = Column(ARRAY(Float), nullable=False)
    noise_level = Column(Float, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class SignalInputORM(Base):
    __tablename__ = "signal_inputs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id = Column(UUID(as_uuid=True), nullable=False)
    frequency_hz = Column(Float, nullable=False)
    phase_rad = Column(Float, nullable=False)
    amplitude_dbm = Column(Float, nullable=False)
    snr_db = Column(Float, nullable=False)
    raw_payload = Column(JSONB, nullable=False)


class SystemConfigORM(Base):
    __tablename__ = "system_config"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(100), nullable=False)
    matrix_a = Column(JSONB, nullable=False)
    matrix_b = Column(JSONB, nullable=False)
    confidence_threshold = Column(Float, nullable=False)
    fallback_threshold = Column(Float, nullable=False)
    is_current = Column(Boolean, nullable=False, default=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ModelVersionORM(Base):
    __tablename__ = "model_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    model_hash = Column(String(64), nullable=False)
    s3_path = Column(String(500), nullable=False)
    is_active = Column(Boolean, nullable=False, default=False)
    performance_metrics = Column(JSONB)
    deployed_at = Column(DateTime(timezone=True))
    deployed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AlertORM(Base):
    __tablename__ = "alerts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(UUID(as_uuid=True), ForeignKey("sessions.id"))
    alert_type = Column(PG_ENUM('state_divergence', 'fallback_streak', 'inference_timeout', 'noise_spike', 'config_asymmetry_violated', 'stream_lag', name='alert_type', create_type=False), nullable=False)
    severity = Column(PG_ENUM('info', 'warning', 'critical', name='alert_severity', create_type=False), nullable=False)
    message = Column(String, nullable=False)
    threshold_value = Column(Float)
    actual_value = Column(Float)
    resolved = Column(Boolean, default=False)
    triggered_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    resolved_at = Column(DateTime(timezone=True))
