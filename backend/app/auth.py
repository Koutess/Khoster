
"""
Khoster authentication routes.

Features:
- Invitation-only registration.
- Secure invitation redemption.
- User login.
- JWT access tokens.
- Current account information.
- Password changes.
- Administrator invitation creation and revocation.
"""

import hashlib
import secrets

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
)
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_admin, get_current_user
from app.models import Invitation, User
from app.schemas import (
    InvitationCreateRequest,
    InvitationCreateResponse,
    LoginRequest,
    PasswordChangeRequest,
    RegisterRequest,
    TokenResponse,
    UserMe,
)
from app.security import (
    create_access_token,
    hash_password,
    verify_password,
)


# ==========================================
# ROUTERS
# ==========================================

router = APIRouter(
    prefix="/api/v1/auth",
    tags=["Authentication"],
)

admin_invitation_router = APIRouter(
    prefix="/api/v1/admin/invitations",
    tags=["Admin - Invitations"],
)


# ==========================================
# HELPERS
# ==========================================

def hash_invitation_code(code: str) -> str:
    """Hash invitation codes before database storage."""

    return hashlib.sha256(
        code.encode("utf-8")
    ).hexdigest()


def create_token_response(user: User) -> TokenResponse:
    """Generate an access token for an authenticated user."""

    expires_in = (
        settings.jwt_access_token_expire_minutes * 60
    )

    token = create_access_token(
        subject=str(user.id),
    )

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
    )


# ==========================================
# REGISTRATION
# ==========================================

@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    data: RegisterRequest,
    db: Session = Depends(get_db),
):
    """
    Register a member using a valid single-use invitation.

    Invitation redemption and account creation happen
    within one database transaction.
    """

    now = datetime.now(timezone.utc)

    invitation = db.scalar(
        select(Invitation)
        .where(
            Invitation.token_hash
            == hash_invitation_code(data.invitation_code)
        )
        .with_for_update()
    )

    if invitation is None:
        raise HTTPException(
            status_code=400,
            detail="Invalid or unavailable invitation.",
        )

    if (
        invitation.redeemed_at is not None
        or invitation.revoked_at is not None
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid or unavailable invitation.",
        )

    if (
        invitation.expires_at is not None
        and invitation.expires_at <= now
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid or unavailable invitation.",
        )

    username = data.username.lower()
    email = str(data.email).lower()

    existing_user = db.scalar(
        select(User.id).where(
            or_(
                func.lower(User.username) == username,
                func.lower(User.email) == email,
            )
        )
    )

    if existing_user is not None:
        raise HTTPException(
            status_code=409,
            detail="Username or email is already in use.",
        )

    user = User(
        username=username,
        email=email,
        password_hash=hash_password(data.password),
        role="member",
        status="active",
        email_verified=False,
    )

    try:
        db.add(user)
        db.flush()

        invitation.redeemed_at = now
        invitation.redeemed_by_id = user.id

        db.commit()
        db.refresh(user)

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Username or email is already in use.",
        )

    return create_token_response(user)


# ==========================================
# LOGIN
# ==========================================

@router.post(
    "/login",
    response_model=TokenResponse,
)
def login(
    data: LoginRequest,
    db: Session = Depends(get_db),
):
    """Authenticate a member and return an access token."""

    identifier = data.identifier.lower()

    user = db.scalar(
        select(User).where(
            or_(
                func.lower(User.username) == identifier,
                func.lower(User.email) == identifier,
            )
        )
    )

    if user is None or not verify_password(
        data.password,
        user.password_hash,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username/email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is not active.",
        )

    user.last_login_at = datetime.now(timezone.utc)

    db.commit()

    return create_token_response(user)


# ==========================================
# CURRENT ACCOUNT
# ==========================================

@router.get(
    "/me",
    response_model=UserMe,
)
def get_me(
    current_user: User = Depends(get_current_user),
):
    """Return information about the authenticated member."""

    return current_user


# ==========================================
# CHANGE PASSWORD
# ==========================================

@router.post(
    "/change-password",
)
def change_password(
    data: PasswordChangeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Change the authenticated user's password."""

    if not verify_password(
        data.current_password,
        current_user.password_hash,
    ):
        raise HTTPException(
            status_code=400,
            detail="Current password is incorrect.",
        )

    if data.current_password == data.new_password:
        raise HTTPException(
            status_code=400,
            detail="Choose a different password.",
        )

    current_user.password_hash = hash_password(
        data.new_password
    )

    db.commit()

    return {
        "message": "Password changed successfully."
    }


# ==========================================
# ADMIN: CREATE INVITATION
# ==========================================

@admin_invitation_router.post(
    "",
    response_model=InvitationCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_invitation(
    data: InvitationCreateRequest,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """
    Generate a single-use registration invitation.

    The original code is returned only once.
    Only its SHA-256 hash is stored in the database.
    """

    code = secrets.token_urlsafe(32)

    expires_at = None

    if data.expires_in_days is not None:
        expires_at = (
            datetime.now(timezone.utc)
            + timedelta(days=data.expires_in_days)
        )

    invitation = Invitation(
        token_hash=hash_invitation_code(code),
        inviter_id=admin.id,
        expires_at=expires_at,
    )

    db.add(invitation)
    db.commit()
    db.refresh(invitation)

    return InvitationCreateResponse(
        id=invitation.id,
        invitation_code=code,
        expires_at=invitation.expires_at,
        created_at=invitation.created_at,
    )


# ==========================================
# ADMIN: REVOKE INVITATION
# ==========================================

@admin_invitation_router.post(
    "/{invitation_id}/revoke",
)
def revoke_invitation(
    invitation_id: UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Revoke an invitation that has not been redeemed."""

    invitation = db.scalar(
        select(Invitation)
        .where(Invitation.id == invitation_id)
        .with_for_update()
    )

    if invitation is None:
        raise HTTPException(
            status_code=404,
            detail="Invitation not found.",
        )

    if invitation.redeemed_at is not None:
        raise HTTPException(
            status_code=409,
            detail="Redeemed invitations cannot be revoked.",
        )

    if invitation.revoked_at is None:
        invitation.revoked_at = datetime.now(timezone.utc)
        db.commit()

    return {
        "message": "Invitation revoked successfully."
    }
