
"""
Khoster member profile routes.

Features:
- View your own profile.
- Edit display name, biography and avatar.
- View public member profiles.
- View published upload history (authenticated members only).
"""

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Post, User
from app.schemas import (
    PaginationInfo,
    PostListResponse,
    ProfileUpdateRequest,
    UserMe,
    UserPublic,
)


router = APIRouter(
    prefix="/api/v1/profiles",
    tags=["Profiles"],
)


# ==========================================
# AVATAR VALIDATION
# ==========================================

def validate_avatar_url(value: str | None) -> str | None:
    """
    Accept HTTPS avatar URLs only.

    Internal storage URLs can be used once the upload
    service provides their public HTTPS address.
    """

    if value is None:
        return None

    value = value.strip()

    if not value:
        return None

    parsed = urlparse(value)

    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise HTTPException(
            status_code=400,
            detail="Avatar URL must be a valid HTTPS URL.",
        )

    return value


# ==========================================
# OWN PROFILE
# ==========================================

@router.get(
    "/me",
    response_model=UserMe,
)
def get_my_profile(
    current_user: User = Depends(get_current_user),
):
    """Return the authenticated member's own profile."""

    return current_user


# ==========================================
# UPDATE OWN PROFILE
# ==========================================

@router.patch(
    "/me",
    response_model=UserMe,
)
def update_my_profile(
    data: ProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Update editable profile information.

    Members cannot change their username, email,
    account status or administrator role through this route.
    """

    updates = data.model_dump(exclude_unset=True)

    if "avatar_url" in updates:
        updates["avatar_url"] = validate_avatar_url(
            updates["avatar_url"]
        )

    for field, value in updates.items():
        setattr(current_user, field, value)

    db.commit()
    db.refresh(current_user)

    return current_user


# ==========================================
# PUBLIC MEMBER PROFILE
# ==========================================

@router.get(
    "/{username}",
    response_model=UserPublic,
)
def get_public_profile(
    username: str,
    db: Session = Depends(get_db),
):
    """
    Return public profile information.

    Email addresses and password information are
    never included in the public response.
    """

    user = db.scalar(
        select(User).where(
            func.lower(User.username) == username.lower(),
            User.status == "active",
        )
    )

    if user is None:
        raise HTTPException(
            status_code=404,
            detail="Member profile not found.",
        )

    return user


# ==========================================
# MEMBER UPLOAD HISTORY
# ==========================================

@router.get(
    "/{username}/uploads",
    response_model=PostListResponse,
)
def get_member_uploads(
    username: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Return a member's published download posts.

    Access is restricted to authenticated members.
    Only approved, non-deleted posts are included.
    """

    member = db.scalar(
        select(User).where(
            func.lower(User.username) == username.lower(),
            User.status == "active",
        )
    )

    if member is None:
        raise HTTPException(
            status_code=404,
            detail="Member not found.",
        )

    filters = [
        Post.author_id == member.id,
        Post.status == "published",
        Post.deleted_at.is_(None),
        Post.post_type == "download",
    ]

    total = db.scalar(
        select(func.count(Post.id)).where(*filters)
    ) or 0

    pages = (
        (total + page_size - 1) // page_size
        if total
        else 0
    )

    posts = db.scalars(
        select(Post)
        .where(*filters)
        .options(
            selectinload(Post.author),
            selectinload(Post.category),
            selectinload(Post.tags),
            selectinload(Post.files),
            selectinload(Post.images),
        )
        .order_by(
            Post.published_at.desc(),
            Post.created_at.desc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PostListResponse(
        items=posts,
        pagination=PaginationInfo(
            page=page,
            page_size=page_size,
            total=total,
            pages=pages,
        ),
    )
