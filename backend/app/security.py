
"""
Khoster authentication and security utilities.

Provides:
- Argon2 password hashing.
- Password verification.
- JWT access-token generation.
- JWT signature and expiry verification.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from pwdlib import PasswordHash

from app.config import settings


# ==========================================
# PASSWORD HASHING
# ==========================================

password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    """
    Hash a password using the recommended Argon2 configuration.

    Never store plain-text passwords.
    """

    if not isinstance(password, str):
        raise TypeError("Password must be a string.")

    if len(password.encode("utf-8")) > 1024:
        raise ValueError("Password is too long.")

    return password_hasher.hash(password)


def verify_password(
    plain_password: str,
    hashed_password: str,
) -> bool:
    """Verify a password against its stored hash."""

    if not isinstance(plain_password, str):
        return False

    if not isinstance(hashed_password, str):
        return False

    if len(plain_password.encode("utf-8")) > 1024:
        return False

    try:
        return password_hasher.verify(
            plain_password,
            hashed_password,
        )
    except (ValueError, TypeError):
        return False


# ==========================================
# JWT CONFIGURATION
# ==========================================

JWT_ALGORITHM = "HS256"
JWT_ISSUER = "khoster"
JWT_AUDIENCE = "khoster-api"


def create_access_token(
    subject: str,
    expires_delta: timedelta | None = None,
) -> str:
    """
    Create a signed JWT access token.

    The subject should be the authenticated user's UUID.
    """

    if not subject or not isinstance(subject, str):
        raise ValueError("A valid token subject is required.")

    now = datetime.now(timezone.utc)

    if expires_delta is None:
        expires_delta = timedelta(
            minutes=settings.jwt_access_token_expire_minutes
        )

    if expires_delta.total_seconds() <= 0:
        raise ValueError("Token expiry must be in the future.")

    expires_at = now + expires_delta

    payload: dict[str, Any] = {
        "sub": subject,
        "iat": now,
        "exp": expires_at,
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "token_type": "access",
    }

    return jwt.encode(
        payload,
        settings.jwt_secret.get_secret_value(),
        algorithm=JWT_ALGORITHM,
    )


# ==========================================
# JWT VERIFICATION
# ==========================================

def decode_access_token(token: str) -> dict[str, Any]:
    """
    Decode and verify a JWT access token.

    Verifies:
    - Signature.
    - Expiration.
    - Issuer.
    - Audience.
    - Required claims.
    - Access-token type.

    Raises jwt.InvalidTokenError when validation fails.
    """

    if not token or not isinstance(token, str):
        raise jwt.InvalidTokenError("Missing access token.")

    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            audience=JWT_AUDIENCE,
            options={
                "require": [
                    "sub",
                    "iat",
                    "exp",
                    "iss",
                    "aud",
                ],
            },
        )

    except jwt.InvalidTokenError:
        raise

    if payload.get("token_type") != "access":
        raise jwt.InvalidTokenError("Invalid token type.")

    subject = payload.get("sub")

    if not isinstance(subject, str) or not subject:
        raise jwt.InvalidTokenError("Invalid token subject.")

    return payload
