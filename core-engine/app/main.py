"""
QRNE-X Core Engine — FastAPI Application
Main application entry point with all route handlers.

Services:
  - Signal Routing (critical path < 10ms)
  - Session Management
  - Configuration & Model Management
  - Health & Metrics
  - Authentication
"""

from fastapi import FastAPI, Depends, HTTPException, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
import numpy as np
import uuid
import time
import asyncio
import json
import structlog

from app.config import get_settings
from app.models import (
    LoginRequest, TokenResponse, UserResponse,
    SignalInput, RoutingRequest, RoutingResponse, RoutingMode,
    SessionCreateRequest, SessionResponse,
    MatrixConfig, ConfigResponse,
    HealthResponse, MetricsSummary,
)
from app.database import get_db, UserORM, SessionORM, RoutingEventORM, SignalInputORM, SystemConfigORM, AlertORM
from app.redis_service import (
    get_redis, close_redis,
    set_session_sigma, get_session_sigma,
    set_session_config, get_session_config,
    acquire_evolution_lock, conditional_set_sigma,
    publish_decision, set_fallback_table, get_fallback_table,
    is_jti_blacklisted,
)
from app.state_engine import StateEngine
from app.onnx_service import ONNXService
from app.auth import (
    hash_password, verify_password,
    create_access_token, create_refresh_token, decode_token,
)
from app.quantum_provider import create_provider

logger = structlog.get_logger()
settings = get_settings()

# ================================================================
# Global Services
# ================================================================

onnx_service = ONNXService(timeout_ms=settings.inference_timeout_ms)


# ================================================================
# Lifespan
# ================================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifecycle: startup & shutdown."""
    logger.info("qrne_core_engine_starting", environment=settings.environment)

    # Initialize Redis connection pool
    await get_redis()

    # Attempt to load ONNX model
    onnx_service.load_model(settings.onnx_model_path)

    yield

    # Shutdown
    await close_redis()
    logger.info("qrne_core_engine_shutdown")


# ================================================================
# FastAPI App
# ================================================================

app = FastAPI(
    title="QRNE-X Core Engine",
    description="Quantum-Resonance Non-Reciprocal Exchange — Signal Routing Engine",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if settings.environment == "development" else [settings.environment],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ================================================================
# Auth Dependencies
# ================================================================

async def get_current_user(
    authorization: str = Header(None),
) -> dict:
    """Extract and validate JWT from Authorization header."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")

    token = authorization.split(" ", 1)[1]
    payload = decode_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    # Check blacklist
    try:
        r = await get_redis()
        jti = payload.get("jti")
        if jti and await is_jti_blacklisted(r, jti):
            raise HTTPException(status_code=401, detail="Token has been revoked")
    except Exception as e:
        # Redis is a performance/security enhancement (revocation + rate limiting),
        # but should not hard-fail auth in local/dev when Redis isn't running.
        logger.warning("redis_blacklist_check_failed", error=str(e))

    return payload


def require_role(*allowed_roles: str):
    """Dependency factory for role-based access control."""
    async def check_role(user: dict = Depends(get_current_user)):
        if user.get("role") not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=f"Required role: {allowed_roles}. Current: {user.get('role')}"
            )
        return user
    return check_role


# ================================================================
# HEALTH ENDPOINTS
# ================================================================

@app.get("/health/live", tags=["Health"])
async def health_live():
    """Liveness probe — is the process running?"""
    return {"status": "alive"}


@app.get("/health/ready", response_model=HealthResponse, tags=["Health"])
async def health_ready():
    """Readiness probe — can this pod serve traffic?"""
    checks = {}

    # Redis check
    try:
        r = await get_redis()
        await r.ping()
        checks["redis"] = "ok"
    except Exception as e:
        checks["redis"] = f"error: {str(e)}"

    # ONNX check
    checks["onnx"] = "loaded" if not onnx_service.is_mock else "mock_mode"

    all_ok = all(v in ("ok", "loaded", "mock_mode") for v in checks.values())

    return HealthResponse(
        status="ready" if all_ok else "degraded",
        service=settings.service_name,
        checks=checks,
    )


@app.get("/health/startup", tags=["Health"])
async def health_startup():
    """Startup probe — has initialization completed?"""
    return {"status": "started", "service": settings.service_name}


# ================================================================
# AUTH ENDPOINTS
# ================================================================

@app.post("/auth/login", response_model=TokenResponse, tags=["Auth"])
async def login(request: LoginRequest, db: AsyncSession = Depends(get_db)):
    """Authenticate user and return JWT tokens."""
    result = await db.execute(select(UserORM).where(UserORM.email == request.email))
    user = result.scalar_one_or_none()

    if not user or not verify_password(request.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is deactivated")

    token, jti, expires = create_access_token(
        user_id=str(user.id),
        email=user.email,
        role=user.role,
    )

    return TokenResponse(
        access_token=token,
        expires_in=settings.jwt_access_token_expire_minutes * 60,
    )


@app.get("/auth/me", response_model=UserResponse, tags=["Auth"])
async def get_me(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get current authenticated user profile."""
    result = await db.execute(select(UserORM).where(UserORM.id == uuid.UUID(user["sub"])))
    db_user = result.scalar_one_or_none()
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")

    return UserResponse(
        id=str(db_user.id),
        email=db_user.email,
        role=db_user.role,
        is_active=db_user.is_active,
        created_at=db_user.created_at,
    )


# ================================================================
# SESSION ENDPOINTS
# ================================================================

@app.post("/sessions", response_model=SessionResponse, status_code=201, tags=["Sessions"])
async def create_session(
    request: SessionCreateRequest,
    req: Request,
    user: dict = Depends(require_role("operator", "admin")),
    db: AsyncSession = Depends(get_db),
):
    """
    Initialize a new routing session.
    Loads config, validates A matrix, pre-computes fallback table,
    initializes state vector σ(0) in Redis.
    """
    # Step 1: Load current system config
    result = await db.execute(
        select(SystemConfigORM).where(SystemConfigORM.is_current == True)
    )
    config = result.scalar_one_or_none()
    if not config:
        raise HTTPException(status_code=500, detail="No active system configuration found")

    matrix_a = config.matrix_a
    matrix_b = config.matrix_b

    # Step 2: Validate A matrix at session init (Layer 2 defense)
    try:
        engine = StateEngine(
            matrix_a=matrix_a,
            matrix_b=matrix_b,
            max_norm=settings.max_norm,
            asymmetry_tolerance=settings.asymmetry_tolerance,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=f"CONFIG_INVALID: {str(e)}")

    # Step 3: Initialize quantum provider
    try:
        provider = create_provider(request.quantum_mode.value)
    except (NotImplementedError, ValueError) as e:
        raise HTTPException(status_code=422, detail=str(e))

    # Step 4: Build config snapshot
    config_snapshot = {
        "matrix_A": matrix_a,
        "matrix_B": matrix_b,
        "confidence_threshold": float(config.confidence_threshold),
        "fallback_threshold": float(config.fallback_threshold),
        "max_norm": settings.max_norm,
        "quantum_provider": request.quantum_mode.value,
    }

    # Step 5: Create session record
    session_id = uuid.uuid4()
    jti = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=24 if settings.environment == "development" else 1)

    client_ip = req.client.host if req.client else "0.0.0.0"

    session_orm = SessionORM(
        id=session_id,
        user_id=uuid.UUID(user["sub"]),
        jwt_jti=jti,
        config_snapshot=config_snapshot,
        status="active",
        quantum_mode=request.quantum_mode.value,
        created_at=now,
        expires_at=expires,
        ip_address=client_ip,
    )
    db.add(session_orm)
    await db.flush()

    # Step 6: Initialize Redis state
    r = await get_redis()
    initial_sigma = provider.get_initial_state()

    await set_session_sigma(r, str(session_id), StateEngine.sigma_to_redis_hash(initial_sigma))
    await set_session_config(r, str(session_id), config_snapshot)

    # Initialize version counter
    await r.set(f"session:{session_id}:version", "0", ex=1800)

    # Step 7: Pre-compute fallback table (default ports per band)
    fallback_table = {
        "2.4GHz": 1,
        "5GHz": 2,
        "6GHz": 3,
    }
    await set_fallback_table(r, str(session_id), fallback_table)

    logger.info(
        "session_created",
        session_id=str(session_id),
        user_id=user["sub"],
        quantum_mode=request.quantum_mode.value,
    )

    return SessionResponse(
        session_id=str(session_id),
        status="active",
        quantum_mode=request.quantum_mode.value,
        expires_at=expires,
        config_snapshot=config_snapshot,
        created_at=now,
    )


@app.get("/sessions/{session_id}", response_model=SessionResponse, tags=["Sessions"])
async def get_session(
    session_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get session details by ID."""
    result = await db.execute(
        select(SessionORM).where(SessionORM.id == uuid.UUID(session_id))
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    # Ownership check (non-admins can only see their own)
    if user.get("role") != "admin" and str(session.user_id) != user["sub"]:
        raise HTTPException(status_code=403, detail="Access denied")

    return SessionResponse(
        session_id=str(session.id),
        status=session.status,
        quantum_mode=session.quantum_mode,
        expires_at=session.expires_at,
        config_snapshot=session.config_snapshot,
        created_at=session.created_at,
    )


# ================================================================
# SIGNAL ROUTING — CRITICAL PATH (Target: < 10ms)
# ================================================================

@app.post("/routing/signal", response_model=RoutingResponse, tags=["Routing"])
async def route_signal(
    request: RoutingRequest,
    user: dict = Depends(require_role("operator", "admin")),
):
    """
    Process a signal routing decision.
    Critical path target: < 10ms end-to-end.

    Workflow: Validate → Retrieve State → Lock → Evolve → Infer → Gate → Publish
    """
    start_time = time.perf_counter()
    signal = request.signal
    session_id = request.session_id

    r = await get_redis()

    # ── Step 1: Retrieve state from Redis ──
    sigma_data = await get_session_sigma(r, session_id)
    if not sigma_data:
        raise HTTPException(status_code=409, detail="STATE_LOST: Session state not found in cache")

    config_data = await get_session_config(r, session_id)
    if not config_data:
        raise HTTPException(status_code=409, detail="Session config not found in cache")

    sigma = StateEngine.redis_hash_to_sigma(sigma_data)
    matrix_a = config_data["matrix_A"]
    matrix_b = config_data["matrix_B"]

    # ── Step 2: Acquire evolution lock ──
    version = await acquire_evolution_lock(r, session_id)

    # ── Step 3: State evolution ──
    engine = StateEngine(
        matrix_a=matrix_a,
        matrix_b=matrix_b,
        max_norm=settings.max_norm,
        asymmetry_tolerance=settings.asymmetry_tolerance,
    )

    input_vector = StateEngine.normalize_signal(
        signal.frequency_hz,
        signal.phase_rad,
        signal.amplitude_dbm,
        signal.snr_db,
    )

    evolution_result = engine.evolve(sigma, input_vector)

    # Handle asymmetry violation
    if not evolution_result.asymmetry_valid:
        raise HTTPException(
            status_code=500,
            detail="CRITICAL: Asymmetry invariant violated at runtime. Session halted."
        )

    # ── Step 4: Conditional write (optimistic lock) ──
    new_sigma_hash = StateEngine.sigma_to_redis_hash(evolution_result.sigma)
    success = await conditional_set_sigma(r, session_id, version, new_sigma_hash)

    retry_count = 0
    while not success and retry_count < settings.max_evolution_retries:
        retry_count += 1
        await asyncio.sleep(0.001)  # 1ms jitter

        # Re-read and re-evolve
        sigma_data = await get_session_sigma(r, session_id)
        if sigma_data:
            sigma = StateEngine.redis_hash_to_sigma(sigma_data)
        version = await acquire_evolution_lock(r, session_id)
        evolution_result = engine.evolve(sigma, input_vector)
        new_sigma_hash = StateEngine.sigma_to_redis_hash(evolution_result.sigma)
        success = await conditional_set_sigma(r, session_id, version, new_sigma_hash)

    if not success:
        raise HTTPException(
            status_code=409,
            detail="Conflict: concurrent state update. Retry-After: 10ms",
            headers={"Retry-After": "0.01"},
        )

    # ── Step 5: ONNX Inference ──
    inference_result = await onnx_service.infer(evolution_result.sigma, input_vector)

    # ── Step 6: Confidence Gate ──
    threshold = config_data.get("confidence_threshold", settings.confidence_threshold)

    if inference_result.confidence >= threshold and not inference_result.timed_out:
        mode = RoutingMode.HYBRID
        output_port = int(np.argmax(inference_result.port_logits)) + 1  # 1-indexed
        isolation_db = inference_result.isolation_estimate
        loss_db = inference_result.loss_estimate
        confidence = inference_result.confidence
    else:
        mode = RoutingMode.FALLBACK
        # Use pre-computed fallback table
        fallback_table = await get_fallback_table(r, session_id)
        output_port = fallback_table.get("2.4GHz", 1) if fallback_table else 1
        isolation_db = 25.0  # Historical average
        loss_db = 2.5
        confidence = 0.0

        # Increment fallback streak
        await r.hincrby(f"session:{session_id}:meta", "fallback_streak", 1)

    # Determine input port from frequency band
    freq = signal.frequency_hz
    if freq < 3e9:
        input_port = 1
    elif freq < 5.5e9:
        input_port = 2
    else:
        input_port = 3

    # ── Step 7: Build response ──
    event_id = str(uuid.uuid4())
    elapsed_ms = (time.perf_counter() - start_time) * 1000

    response = RoutingResponse(
        event_id=event_id,
        session_id=session_id,
        input_port=input_port,
        output_port=output_port,
        isolation_db=round(isolation_db, 2),
        loss_db=round(loss_db, 2),
        confidence=round(confidence, 3),
        mode=mode,
        latency_ms=round(elapsed_ms, 2),
        sigma_norm=round(evolution_result.norm, 4),
        fallback_streak=0,
        timestamp=datetime.now(timezone.utc),
    )

    # ── Step 8: Async publish to Redis Stream (fire-and-forget) ──
    asyncio.create_task(_publish_decision(r, response, signal))

    return response


async def _publish_decision(r, response: RoutingResponse, signal: SignalInput):
    """Background task: publish to Redis Stream for persistence and WebSocket broadcast."""
    try:
        decision = {
            "event_id": response.event_id,
            "session_id": response.session_id,
            "input_port": response.input_port,
            "output_port": response.output_port,
            "isolation_db": response.isolation_db,
            "loss_db": response.loss_db,
            "confidence": response.confidence,
            "mode": response.mode.value,
            "latency_ms": response.latency_ms,
            "sigma_norm": response.sigma_norm,
            "timestamp": response.timestamp.isoformat(),
            "frequency_hz": signal.frequency_hz,
            "amplitude_dbm": signal.amplitude_dbm,
        }
        await publish_decision(r, decision)
    except Exception as e:
        logger.error("decision_publish_failed", error=str(e), event_id=response.event_id)


# ================================================================
# CONFIG ENDPOINTS
# ================================================================

@app.get("/config/current", response_model=ConfigResponse, tags=["Config"])
async def get_current_config(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get the currently active system configuration."""
    result = await db.execute(
        select(SystemConfigORM).where(SystemConfigORM.is_current == True)
    )
    config = result.scalar_one_or_none()
    if not config:
        raise HTTPException(status_code=404, detail="No active configuration found")

    return ConfigResponse(
        id=str(config.id),
        name=config.name,
        matrix_a=config.matrix_a,
        matrix_b=config.matrix_b,
        confidence_threshold=float(config.confidence_threshold),
        fallback_threshold=float(config.fallback_threshold),
        is_current=config.is_current,
        created_at=config.created_at,
    )


@app.post("/config", response_model=ConfigResponse, status_code=201, tags=["Config"])
async def create_config(
    config: MatrixConfig,
    user: dict = Depends(require_role("admin")),
    db: AsyncSession = Depends(get_db),
):
    """Create a new system configuration (admin only). Validates A matrix constraints."""
    # Deactivate previous config
    result = await db.execute(
        select(SystemConfigORM).where(SystemConfigORM.is_current == True)
    )
    current = result.scalar_one_or_none()
    if current:
        current.is_current = False

    new_config = SystemConfigORM(
        name=config.name,
        matrix_a=config.matrix_a,
        matrix_b=config.matrix_b,
        confidence_threshold=config.confidence_threshold,
        fallback_threshold=config.fallback_threshold,
        is_current=True,
        created_by=uuid.UUID(user["sub"]),
    )
    db.add(new_config)
    await db.flush()

    return ConfigResponse(
        id=str(new_config.id),
        name=new_config.name,
        matrix_a=new_config.matrix_a,
        matrix_b=new_config.matrix_b,
        confidence_threshold=float(new_config.confidence_threshold),
        fallback_threshold=float(new_config.fallback_threshold),
        is_current=new_config.is_current,
        created_at=new_config.created_at,
    )


# ================================================================
# METRICS ENDPOINTS
# ================================================================

@app.get("/metrics/summary", response_model=MetricsSummary, tags=["Metrics"])
async def get_metrics_summary(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get real-time metrics summary."""
    # Active sessions
    active_result = await db.execute(
        select(func.count()).select_from(SessionORM).where(SessionORM.status == "active")
    )
    active_sessions = active_result.scalar() or 0

    # Routing events (last hour)
    one_hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    events_result = await db.execute(
        select(
            func.count(),
            func.avg(RoutingEventORM.confidence),
            func.avg(RoutingEventORM.latency_ms),
            func.avg(RoutingEventORM.isolation_db),
        ).where(RoutingEventORM.event_time >= one_hour_ago)
    )
    row = events_result.one()
    total_events = row[0] or 0
    avg_confidence = float(row[1]) if row[1] else 0.0
    avg_latency = float(row[2]) if row[2] else 0.0
    avg_isolation = float(row[3]) if row[3] else 0.0

    # Fallback rate
    fallback_result = await db.execute(
        select(func.count()).select_from(RoutingEventORM).where(
            RoutingEventORM.event_time >= one_hour_ago,
            RoutingEventORM.mode == "fallback",
        )
    )
    fallback_count = fallback_result.scalar() or 0
    fallback_rate = (fallback_count / total_events * 100) if total_events > 0 else 0.0

    return MetricsSummary(
        active_sessions=active_sessions,
        total_routing_events=total_events,
        avg_confidence=round(avg_confidence, 3),
        avg_latency_ms=round(avg_latency, 2),
        fallback_rate=round(fallback_rate, 2),
        avg_isolation_db=round(avg_isolation, 2),
    )


# ================================================================
# ROUTING HISTORY
# ================================================================

@app.get("/routing/history/{session_id}", tags=["Routing"])
async def get_routing_history(
    session_id: str,
    limit: int = 100,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get routing event history for a session."""
    # Ownership check
    session_result = await db.execute(
        select(SessionORM).where(SessionORM.id == uuid.UUID(session_id))
    )
    session = session_result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if user.get("role") != "admin" and str(session.user_id) != user["sub"]:
        raise HTTPException(status_code=403, detail="Access denied")

    events_result = await db.execute(
        select(RoutingEventORM)
        .where(RoutingEventORM.session_id == uuid.UUID(session_id))
        .order_by(RoutingEventORM.event_time.desc())
        .limit(min(limit, 500))
    )
    events = events_result.scalars().all()

    return [
        {
            "event_id": str(e.event_id),
            "event_time": e.event_time.isoformat(),
            "input_port": e.input_port,
            "output_port": e.output_port,
            "isolation_db": float(e.isolation_db),
            "loss_db": float(e.loss_db),
            "confidence": float(e.confidence),
            "mode": e.mode,
            "latency_ms": float(e.latency_ms),
        }
        for e in events
    ]
