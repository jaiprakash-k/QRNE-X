"""
QRNE-X Pydantic Models
Strict validation boundaries for all API input/output contracts.
"""

from pydantic import BaseModel, Field, field_validator
from typing import Optional, List
from enum import Enum
from datetime import datetime
import uuid
import math


# ================================================================
# ENUMS
# ================================================================

class UserRole(str, Enum):
    ADMIN = "admin"
    OPERATOR = "operator"
    VIEWER = "viewer"


class SessionStatus(str, Enum):
    ACTIVE = "active"
    DEGRADED = "degraded"
    CLOSED = "closed"
    SUSPENDED = "suspended"


class QuantumMode(str, Enum):
    MOCK = "mock"
    SIM = "sim"
    HARDWARE = "hardware"


class RoutingMode(str, Enum):
    HYBRID = "hybrid"
    FALLBACK = "fallback"
    RULE_BASED = "rule_based"


class AlertType(str, Enum):
    STATE_DIVERGENCE = "state_divergence"
    FALLBACK_STREAK = "fallback_streak"
    INFERENCE_TIMEOUT = "inference_timeout"
    NOISE_SPIKE = "noise_spike"
    CONFIG_ASYMMETRY_VIOLATED = "config_asymmetry_violated"
    STREAM_LAG = "stream_lag"


class AlertSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


# ================================================================
# AUTH MODELS
# ================================================================

class LoginRequest(BaseModel):
    email: str = Field(..., max_length=255)
    password: str = Field(..., min_length=8, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    session_id: Optional[str] = None


class UserResponse(BaseModel):
    id: str
    email: str
    role: UserRole
    is_active: bool
    created_at: datetime


# ================================================================
# SIGNAL INPUT — Strict Physical Bounds
# ================================================================

class SignalInput(BaseModel):
    """
    RF Signal input with strict physical validity checks.
    No malformed data reaches the State Engine.
    """
    frequency_hz: float = Field(
        ...,
        ge=100e6, le=6e9,
        description="Signal frequency in Hz (100 MHz – 6 GHz)"
    )
    phase_rad: float = Field(
        ...,
        ge=-math.pi, le=math.pi,
        description="Signal phase in radians (-π to +π)"
    )
    amplitude_dbm: float = Field(
        ...,
        ge=-100.0, le=30.0,
        description="Signal amplitude in dBm (-100 to +30)"
    )
    snr_db: float = Field(
        ...,
        gt=-20.0,
        description="Signal-to-noise ratio in dB (> -20)"
    )

    @field_validator("frequency_hz", "phase_rad", "amplitude_dbm", "snr_db", mode="before")
    @classmethod
    def must_be_numeric(cls, v, info):
        """Reject non-numeric inputs — Pydantic coercion disabled for signal fields."""
        if not isinstance(v, (int, float)):
            raise ValueError(f"{info.field_name} must be a numeric value, got {type(v).__name__}")
        if math.isnan(v) or math.isinf(v):
            raise ValueError(f"{info.field_name} must be a finite number")
        return v


class RoutingRequest(BaseModel):
    """Full routing request wrapping a signal input with session context."""
    session_id: str = Field(..., description="Active session UUID")
    signal: SignalInput


# ================================================================
# ROUTING OUTPUT — Standard Output Contract
# ================================================================

class RoutingResponse(BaseModel):
    """Standard output contract — returned on every routing decision."""
    event_id: str
    session_id: str
    input_port: int = Field(..., ge=1, le=3)
    output_port: int = Field(..., ge=1, le=3)
    isolation_db: float
    loss_db: float
    confidence: float = Field(..., ge=0.0, le=1.0)
    mode: RoutingMode
    latency_ms: float
    sigma_norm: float
    fallback_streak: int
    timestamp: datetime


# ================================================================
# SESSION MODELS
# ================================================================

class SessionCreateRequest(BaseModel):
    quantum_mode: QuantumMode = QuantumMode.MOCK


class SessionResponse(BaseModel):
    session_id: str
    status: SessionStatus
    quantum_mode: QuantumMode
    expires_at: datetime
    config_snapshot: dict
    created_at: datetime


# ================================================================
# CONFIG MODELS
# ================================================================

class MatrixConfig(BaseModel):
    """System configuration for the state engine matrices."""
    name: str = Field(..., max_length=100)
    matrix_a: List[List[float]] = Field(
        ...,
        description="2×2 non-symmetric transition matrix"
    )
    matrix_b: List[List[float]] = Field(
        ...,
        description="2×1 coupling vector"
    )
    confidence_threshold: float = Field(default=0.75, ge=0.0, le=1.0)
    fallback_threshold: float = Field(default=0.50, ge=0.0, le=1.0)

    @field_validator("matrix_a")
    @classmethod
    def validate_matrix_a(cls, v):
        if len(v) != 2 or any(len(row) != 2 for row in v):
            raise ValueError("matrix_a must be a 2×2 matrix")
        # Asymmetry check: A[0][1] != A[1][0]
        if abs(v[0][1] - v[1][0]) <= 1e-9:
            raise ValueError(
                f"Non-reciprocity violated: A[0][1]={v[0][1]} ≈ A[1][0]={v[1][0]}. "
                "Matrix A must be non-symmetric (A ≠ Aᵀ)."
            )
        return v

    @field_validator("matrix_b")
    @classmethod
    def validate_matrix_b(cls, v):
        if len(v) != 2 or any(len(row) != 1 for row in v):
            raise ValueError("matrix_b must be a 2×1 vector")
        return v


class ConfigResponse(BaseModel):
    id: str
    name: str
    matrix_a: list
    matrix_b: list
    confidence_threshold: float
    fallback_threshold: float
    is_current: bool
    created_at: datetime


# ================================================================
# HEALTH / METRICS
# ================================================================

class HealthResponse(BaseModel):
    status: str
    service: str
    version: str = "1.0.0"
    checks: dict


class MetricsSummary(BaseModel):
    active_sessions: int
    total_routing_events: int
    avg_confidence: float
    avg_latency_ms: float
    fallback_rate: float
    avg_isolation_db: float
