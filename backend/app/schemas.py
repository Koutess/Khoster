
"""
Khoster API schemas.

Pydantic models for request validation and API responses.
Uses Pydantic v2.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from urllib.parse import urlparse

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
)


# ==========================================
# COMMON TYPES AND CONFIGURATION
# ==========================================

PostType = Literal[
    "download",
    "external_link",
    "announcement",
    "text",
]

PostStatus = Literal[
    "pending",
    "published",
    "rejected",
]

UserRole = Literal["admin", "member"]

UserStatus = Literal["active", "suspended"]


class APIModel(BaseModel):
    """Base configuration for Khoster API models."""

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        str_strip_whitespace=True,
    )


# ==========================================
# AUTHENTICATION
# ==========================================

class RegisterRequest(APIModel):
    username: str = Field(
        min_length=3,
        max_length=30,
        pattern=r"^[a-zA-Z0-9_]+$",
    )

    email: EmailStr

    password: str = Field(
        min_length=12,
        max_length=128,
    )

    invitation_code: str = Field(
        min_length=20,
        max_length=256,
    )


class LoginRequest(APIModel):
    identifier: str = Field(
        min_length=3,
        max_length=320,
    )

    password: str = Field(
        min_length=1,
        max_length=128,
    )


class TokenResponse(APIModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class PasswordChangeRequest(APIModel):
    current_password: str = Field(
        min_length=1,
        max_length=128,
    )

    new_password: str = Field(
        min_length=12,
        max_length=128,
    )


# ==========================================
# USERS AND PROFILES
# ==========================================

class UserPublic(APIModel):
    id: UUID
    username: str
    display_name: str | None = None
    bio: str | None = None
    avatar_url: str | None = None
    role: UserRole
    created_at: datetime


class UserMe(UserPublic):
    email: EmailStr
    email_verified: bool
    status: UserStatus
    last_login_at: datetime | None = None


class ProfileUpdateRequest(APIModel):
    display_name: str | None = Field(
        default=None,
        max_length=60,
    )

    bio: str | None = Field(
        default=None,
        max_length=1000,
    )

    avatar_url: str | None = Field(
        default=None,
        max_length=2048,
    )


# ==========================================
# ADMIN USER MANAGEMENT
# ==========================================

class AdminUserUpdateRequest(APIModel):
    role: UserRole | None = None
    status: UserStatus | None = None


class UserListItem(UserPublic):
    email: EmailStr
    status: UserStatus
    email_verified: bool
    last_login_at: datetime | None = None


# ==========================================
# INVITATIONS
# ==========================================

class InvitationCreateRequest(APIModel):
    expires_in_days: int | None = Field(
        default=7,
        ge=1,
        le=365,
    )


class InvitationCreateResponse(APIModel):
    id: UUID
    invitation_code: str
    expires_at: datetime | None = None
    created_at: datetime


class InvitationOut(APIModel):
    id: UUID
    inviter_id: UUID | None = None
    redeemed_by_id: UUID | None = None
    expires_at: datetime | None = None
    redeemed_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


# ==========================================
# CATEGORIES
# ==========================================

class CategoryCreateRequest(APIModel):
    name: str = Field(
        min_length=2,
        max_length=80,
    )

    slug: str = Field(
        min_length=2,
        max_length=100,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    )

    description: str | None = Field(
        default=None,
        max_length=1000,
    )


class CategoryUpdateRequest(APIModel):
    name: str | None = Field(
        default=None,
        min_length=2,
        max_length=80,
    )

    slug: str | None = Field(
        default=None,
        min_length=2,
        max_length=100,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    )

    description: str | None = Field(
        default=None,
        max_length=1000,
    )


class CategoryOut(APIModel):
    id: UUID
    name: str
    slug: str
    description: str | None = None
    created_at: datetime


# ==========================================
# TAGS
# ==========================================

class TagOut(APIModel):
    id: UUID
    name: str
    slug: str


# ==========================================
# POST CREATION AND EDITING
# ==========================================

class PostCreateRequest(APIModel):
    title: str = Field(
        min_length=3,
        max_length=180,
    )

    description: str = Field(
        default="",
        max_length=20000,
    )

    post_type: PostType

    category_id: UUID | None = None

    tags: list[str] = Field(
        default_factory=list,
        max_length=20,
    )

    external_url: str | None = Field(
        default=None,
        max_length=2048,
    )

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, tags: list[str]) -> list[str]:
        cleaned = []

        for tag in tags:
            tag = tag.strip().lower()

            if not tag:
                continue

            if len(tag) > 50:
                raise ValueError("Tags cannot exceed 50 characters.")

            if tag not in cleaned:
                cleaned.append(tag)

        return cleaned

    @field_validator("external_url")
    @classmethod
    def validate_external_url(
        cls,
        value: str | None,
    ) -> str | None:
        if value is None:
            return None

        parsed = urlparse(value)

        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("A valid HTTP or HTTPS URL is required.")

        return value


class AdminPostUpdateRequest(APIModel):
    title: str | None = Field(
        default=None,
        min_length=3,
        max_length=180,
    )

    description: str | None = Field(
        default=None,
        max_length=20000,
    )

    category_id: UUID | None = None

    tags: list[str] | None = Field(
        default=None,
        max_length=20,
    )

    external_url: str | None = Field(
        default=None,
        max_length=2048,
    )


class ModerationRejectRequest(APIModel):
    reason: str = Field(
        min_length=3,
        max_length=2000,
    )


# ==========================================
# POST FILES AND IMAGES
# ==========================================

class PostFileOut(APIModel):
    id: UUID
    original_filename: str
    content_type: str | None = None
    file_size: int
    sha256: str | None = None
    status: str
    is_primary: bool
    download_count: int
    created_at: datetime


class PostImageOut(APIModel):
    id: UUID
    image_type: str
    image_url: str | None = None
    alt_text: str | None = None
    sort_order: int
    created_at: datetime


# ==========================================
# POSTS AND POST RESPONSES
# ==========================================

class PostOut(APIModel):
    id: UUID
    title: str
    slug: str
    description: str
    post_type: PostType
    status: PostStatus

    author: UserPublic | None = None
    category: CategoryOut | None = None
    tags: list[TagOut] = Field(default_factory=list)

    files: list[PostFileOut] = Field(default_factory=list)
    images: list[PostImageOut] = Field(default_factory=list)

    external_url: str | None = None

    view_count: int
    download_count: int

    created_at: datetime
    updated_at: datetime
    published_at: datetime | None = None


class AdminPostOut(PostOut):
    rejection_reason: str | None = None
    reviewed_by_id: UUID | None = None
    reviewed_at: datetime | None = None


# ==========================================
# POST REVISIONS
# ==========================================

class PostRevisionCreateRequest(APIModel):
    title: str = Field(
        min_length=3,
        max_length=180,
    )

    description: str = Field(
        max_length=20000,
    )


class PostRevisionOut(APIModel):
    id: UUID
    post_id: UUID
    submitted_by_id: UUID | None = None
    title: str
    description: str
    status: Literal["pending", "approved", "rejected"]
    reviewer_id: UUID | None = None
    review_reason: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime


# ==========================================
# COMMENTS
# ==========================================

class CommentCreateRequest(APIModel):
    body: str = Field(
        min_length=1,
        max_length=5000,
    )


class CommentOut(APIModel):
    id: UUID
    post_id: UUID
    author: UserPublic | None = None
    body: str
    created_at: datetime
    updated_at: datetime


class AdminCommentUpdateRequest(APIModel):
    is_hidden: bool


# ==========================================
# UPLOAD INITIALIZATION
# ==========================================

class UploadInitRequest(APIModel):
    original_filename: str = Field(
        min_length=1,
        max_length=512,
    )

    file_size: int = Field(
        gt=0,
    )

    content_type: str | None = Field(
        default=None,
        max_length=255,
    )

    sha256: str | None = Field(
        default=None,
        pattern=r"^[a-fA-F0-9]{64}$",
    )

    post_id: UUID | None = None


class UploadInitResponse(APIModel):
    session_id: UUID
    provider: str
    object_key: str
    status: str
    expires_at: datetime | None = None


# ==========================================
# MULTIPART UPLOADS
# ==========================================

class UploadPartSignRequest(APIModel):
    part_numbers: list[int] = Field(
        min_length=1,
        max_length=10000,
    )

    @field_validator("part_numbers")
    @classmethod
    def validate_part_numbers(
        cls,
        numbers: list[int],
    ) -> list[int]:
        if any(number < 1 for number in numbers):
            raise ValueError("Part numbers must be positive.")

        if len(set(numbers)) != len(numbers):
            raise ValueError("Part numbers must be unique.")

        return numbers


class UploadPartURL(APIModel):
    part_number: int
    upload_url: str


class UploadPartSignResponse(APIModel):
    parts: list[UploadPartURL]


class CompletedUploadPart(APIModel):
    part_number: int = Field(ge=1)
    etag: str = Field(min_length=1, max_length=512)


class UploadCompleteRequest(APIModel):
    parts: list[CompletedUploadPart] = Field(
        min_length=1,
        max_length=10000,
    )

    sha256: str | None = Field(
        default=None,
        pattern=r"^[a-fA-F0-9]{64}$",
    )


class UploadSessionOut(APIModel):
    id: UUID
    provider: str
    original_filename: str
    file_size: int
    status: str
    completed_parts: list[dict[str, Any]]
    expires_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime


# ==========================================
# DOWNLOAD LINKS
# ==========================================

class DownloadURLResponse(APIModel):
    download_url: str
    expires_at: datetime | None = None
    filename: str


# ==========================================
# NOTIFICATIONS
# ==========================================

class NotificationOut(APIModel):
    id: UUID
    notification_type: str
    title: str
    message: str
    payload: dict[str, Any]
    read_at: datetime | None = None
    created_at: datetime


# ==========================================
# PAGINATION
# ==========================================

class PaginationInfo(APIModel):
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)
    total: int = Field(ge=0)
    pages: int = Field(ge=0)


class PostListResponse(APIModel):
    items: list[PostOut]
    pagination: PaginationInfo


class UserListResponse(APIModel):
    items: list[UserListItem]
    pagination: PaginationInfo


class CommentListResponse(APIModel):
    items: list[CommentOut]
    pagination: PaginationInfo
