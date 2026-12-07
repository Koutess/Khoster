
"""
Khoster API dependencies.

Provides reusable authentication and authorization
dependencies for FastAPI endpoints.
"""

from uuid import UUID

import jwt

from fastapi import Depends, HTTPException, status
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
)
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.security import decode_access_token


# ==========================================
# AUTHENTICATION SCHEME
# ==========================================

bearer_scheme = HTTPBearer(auto_error=False)


# ==========================================
# CURRENT USER
# ==========================================

def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(
        bearer_scheme
    ),
    db: Session = Depends(get_db),
) -> User:
    """
    Return the authenticated active user.

    Rejects requests with missing, invalid or expired
    access tokens and inactive accounts.
    """

    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None:
        raise unauthorized

    if credentials.scheme.lower() != "bearer":
        raise unauthorized

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = UUID(payload["sub"])

    except (jwt.InvalidTokenError, ValueError, KeyError, TypeError):
        raise unauthorized

    user = db.get(User, user_id)

    if user is None:
        raise unauthorized

    if user.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is not active.",
        )

    return user


# ==========================================
# ADMINISTRATOR PERMISSIONS
# ==========================================

def get_current_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """
    Require an active administrator account.

    Hiding admin buttons in the frontend is not security.
    Administrative API routes must use this dependency.
    """

    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator permissions required.",
        )

    return current_user
