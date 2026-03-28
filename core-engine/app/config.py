"""
QRNE-X Core Engine Configuration
Pydantic-based settings with environment variable injection.
"""

from pydantic_settings import BaseSettings
from pydantic import Field
from functools import lru_cache


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Database
    database_url: str = Field(
        default="postgresql+asyncpg://qrne_admin:qrne_secret_2026@localhost:5432/qrne_x",
        description="Async PostgreSQL connection string"
    )

    # Redis
    redis_url: str = Field(
        default="redis://:qrne_redis_2026@localhost:6379/0",
        description="Redis connection string"
    )

    # JWT
    jwt_public_key_path: str = Field(
        default="./keys/public.pem",
        description="Path to RS256 public key for JWT verification"
    )
    jwt_algorithm: str = "RS256"
    jwt_access_token_expire_minutes: int = 15
    jwt_refresh_token_expire_days: int = 7

    # ONNX
    onnx_model_path: str = Field(
        default="./models/router_model.onnx",
        description="Path to the ONNX model file"
    )

    # Engine
    confidence_threshold: float = 0.75
    fallback_threshold: float = 0.50
    max_norm: float = 10.0
    asymmetry_tolerance: float = 1e-9
    max_evolution_retries: int = 3
    inference_timeout_ms: int = 8
    adapter_update_interval: int = 50

    # Application
    environment: str = "development"
    log_level: str = "DEBUG"
    service_name: str = "qrne-core-engine"

    model_config = {"env_file": ".env", "extra": "ignore"}


@lru_cache()
def get_settings() -> Settings:
    return Settings()
