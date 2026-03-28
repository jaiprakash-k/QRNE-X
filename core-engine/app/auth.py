"""
QRNE-X Auth Service
JWT RS256 token creation, verification, and password management.
"""

from datetime import datetime, timedelta, timezone
from jose import jwt, JWTError
from passlib.context import CryptContext
from pathlib import Path
import uuid
import structlog

from app.config import get_settings

logger = structlog.get_logger()
settings = get_settings()

# Password hashing
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Load RSA keys
_private_key: str | None = None
_public_key: str | None = None


def _load_keys():
    global _private_key, _public_key

    pub_path = Path(settings.jwt_public_key_path)
    if pub_path.exists():
        _public_key = pub_path.read_text()
    else:
        logger.warning("jwt_public_key_not_found", path=str(pub_path))

    # Private key for token signing (only needed by auth service)
    priv_path = pub_path.parent / "private.pem"
    if priv_path.exists():
        _private_key = priv_path.read_text()
    else:
        logger.warning("jwt_private_key_not_found", path=str(priv_path))


_load_keys()


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def create_access_token(
    user_id: str,
    email: str,
    role: str,
    session_id: str | None = None,
) -> tuple[str, str, datetime]:
    """
    Create a RS256-signed JWT access token.

    Returns:
        Tuple of (token_string, jti, expiry_datetime)
    """
    jti = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=settings.jwt_access_token_expire_minutes)

    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "jti": jti,
        "session_id": session_id,
        "iat": now,
        "exp": expires,
        "iss": "qrne-x-auth",
    }

    token = jwt.encode(payload, _private_key, algorithm=settings.jwt_algorithm)
    return token, jti, expires


def create_refresh_token(user_id: str) -> tuple[str, datetime]:
    """Create a long-lived refresh token."""
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=settings.jwt_refresh_token_expire_days)

    payload = {
        "sub": user_id,
        "type": "refresh",
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": expires,
        "iss": "qrne-x-auth",
    }

    token = jwt.encode(payload, _private_key, algorithm=settings.jwt_algorithm)
    return token, expires


def decode_token(token: str) -> dict | None:
    """
    Verify and decode a JWT token using the RS256 public key.
    Returns the payload dict or None if invalid.
    """
    try:
        payload = jwt.decode(
            token,
            _public_key,
            algorithms=[settings.jwt_algorithm],
            issuer="qrne-x-auth",
        )
        return payload
    except JWTError as e:
        logger.warning("jwt_decode_failed", error=str(e))
        return None
