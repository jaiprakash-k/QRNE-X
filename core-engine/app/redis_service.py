"""
QRNE-X Redis Service
Handles state persistence, optimistic locking, and stream publishing.
"""

import redis.asyncio as redis
import json
import structlog
from typing import Optional
from app.config import get_settings

logger = structlog.get_logger()

settings = get_settings()

# Global Redis connection pool
redis_pool: Optional[redis.Redis] = None


async def get_redis() -> redis.Redis:
    """Get or create the Redis connection pool."""
    global redis_pool
    if redis_pool is None:
        redis_pool = redis.from_url(
            settings.redis_url,
            decode_responses=False,
            max_connections=50,
        )
    return redis_pool


async def close_redis():
    """Close the Redis connection pool."""
    global redis_pool
    if redis_pool:
        await redis_pool.close()
        redis_pool = None


# ================================================================
# Session State Operations
# ================================================================

async def set_session_sigma(r: redis.Redis, session_id: str, sigma_hash: dict, ttl: int = 1800) -> None:
    """Write σ vector to Redis as a hash. TTL default: 30 minutes."""
    key = f"session:{session_id}:sigma"
    await r.hset(key, mapping=sigma_hash)
    await r.expire(key, ttl)


async def get_session_sigma(r: redis.Redis, session_id: str) -> Optional[dict]:
    """Retrieve σ vector hash from Redis. Returns None if missing."""
    key = f"session:{session_id}:sigma"
    data = await r.hgetall(key)
    if not data:
        return None
    return data


async def set_session_config(r: redis.Redis, session_id: str, config: dict, ttl: int = 1800) -> None:
    """Write session config (A, B, thresholds) to Redis."""
    key = f"session:{session_id}:config"
    await r.set(key, json.dumps(config), ex=ttl)


async def get_session_config(r: redis.Redis, session_id: str) -> Optional[dict]:
    """Retrieve session config from Redis."""
    key = f"session:{session_id}:config"
    data = await r.get(key)
    if not data:
        return None
    return json.loads(data)


# ================================================================
# Optimistic Locking
# ================================================================

# Lua script for atomic compare-and-set on sigma
SIGMA_CAS_SCRIPT = """
local version_key = KEYS[1]
local sigma_key = KEYS[2]
local expected_version = ARGV[1]
local real0 = ARGV[2]
local imag0 = ARGV[3]
local real1 = ARGV[4]
local imag1 = ARGV[5]
local ttl = ARGV[6]

local current_version = redis.call('GET', version_key)
if current_version ~= expected_version then
    return 0
end

redis.call('HSET', sigma_key, 'real0', real0, 'imag0', imag0, 'real1', real1, 'imag1', imag1)
redis.call('EXPIRE', sigma_key, ttl)
return 1
"""


async def acquire_evolution_lock(r: redis.Redis, session_id: str) -> int:
    """
    Atomically increment version counter for optimistic locking.
    Returns the new version number.
    """
    key = f"session:{session_id}:version"
    version = await r.incr(key)
    await r.expire(key, 1800)  # 30-min TTL
    return version


async def conditional_set_sigma(
    r: redis.Redis,
    session_id: str,
    expected_version: int,
    sigma_hash: dict,
    ttl: int = 1800,
) -> bool:
    """
    Atomically set sigma only if version matches (compare-and-set).
    Implemented via Lua script for single round-trip atomicity.
    """
    version_key = f"session:{session_id}:version"
    sigma_key = f"session:{session_id}:sigma"

    result = await r.eval(
        SIGMA_CAS_SCRIPT,
        2,
        version_key,
        sigma_key,
        str(expected_version),
        sigma_hash["real0"],
        sigma_hash["imag0"],
        sigma_hash["real1"],
        sigma_hash["imag1"],
        str(ttl),
    )
    return result == 1


# ================================================================
# Redis Streams — Decision Publishing
# ================================================================

async def publish_decision(r: redis.Redis, decision: dict) -> str:
    """
    Publish a routing decision to the Redis Stream.
    Returns the stream entry ID.
    """
    stream_key = "stream:decisions"
    # Serialize complex values to strings for Redis
    flat = {k: json.dumps(v) if isinstance(v, (dict, list)) else str(v) for k, v in decision.items()}
    entry_id = await r.xadd(stream_key, flat, maxlen=1_000_000)
    return entry_id


async def read_decisions(
    r: redis.Redis,
    last_id: str = "0-0",
    count: int = 100,
    block_ms: int = 5000,
) -> list:
    """Read new decisions from the stream (consumer usage)."""
    stream_key = "stream:decisions"
    entries = await r.xread({stream_key: last_id}, count=count, block=block_ms)
    return entries


# ================================================================
# Fallback Table
# ================================================================

async def set_fallback_table(r: redis.Redis, session_id: str, table: dict, ttl: int = 1800) -> None:
    """Store the pre-computed fallback routing table for a session."""
    key = f"session:{session_id}:fallback_table"
    await r.hset(key, mapping={k: str(v) for k, v in table.items()})
    await r.expire(key, ttl)


async def get_fallback_table(r: redis.Redis, session_id: str) -> Optional[dict]:
    """Retrieve the fallback routing table."""
    key = f"session:{session_id}:fallback_table"
    data = await r.hgetall(key)
    if not data:
        return None
    return {k.decode(): int(v) for k, v in data.items()}


# ================================================================
# JWT Blacklist
# ================================================================

async def blacklist_jti(r: redis.Redis, jti: str, ttl: int) -> None:
    """Add a JWT ID to the revocation blacklist."""
    key = f"blacklist:jti:{jti}"
    await r.set(key, "1", ex=ttl)


async def is_jti_blacklisted(r: redis.Redis, jti: str) -> bool:
    """Check if a JWT ID has been revoked."""
    key = f"blacklist:jti:{jti}"
    return await r.exists(key) > 0


# ================================================================
# Rate Limiting
# ================================================================

async def check_rate_limit(r: redis.Redis, user_id: str, endpoint: str, max_requests: int, window_sec: int = 60) -> bool:
    """
    Token bucket rate limiter.
    Returns True if the request is allowed, False if rate-limited.
    """
    key = f"ratelimit:{user_id}:{endpoint}"
    current = await r.incr(key)
    if current == 1:
        await r.expire(key, window_sec)
    return current <= max_requests
