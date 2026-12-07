
"""
Khoster administration API.

Features:
- Secure first-administrator bootstrap.
- Dashboard statistics.
- User listing and search.
- User role and account-status management.
- Protection against removing the last active administrator.
- Storage usage statistics.
- Upload-session monitoring.
- Manual incomplete-upload cancellation.
- Searchable administrative audit logs.
- Email queue statistics.

All administrative operations require backend authorization,
except the one-time bootstrap endpoint, which requires
the configured secret and an empty administrator table.
"""

import secrets
from datetime import datetime, timezone
from uuid import UUID

from email_validator import validate_email, EmailNotValidError
from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    status,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_admin
from app.models import (
    AuditLog,
    Comment,
    DownloadEvent,
    EmailOutbox,
    Invitation,
    Notification,
    Post,
    PostFile,
    UploadSession,
    User,
)
from app.schemas import (
    PaginationInfo,
    UserListResponse,
    UserMe,
)
from app.security import hash_password
from app.storage import (
    StorageError,
    get_storage_provider,
)


# ==========================================
# ROUTER
# ==========================================

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["Administration"],
)


# ==========================================
# BOOTSTRAP SCHEMA
# ==========================================

class BootstrapAdminRequest(BaseModel):
    """Information required for initial administrator setup."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(
        min_length=3,
        max_length=30,
        pattern=r"^[a-zA-Z0-9_]+$",
    )

    email: str = Field(
        min_length=5,
        max_length=320,
    )

    password: str = Field(
        min_length=12,
        max_length=128,
    )


# ==========================================
# HELPERS
# ==========================================

def write_audit(
    db: Session,
    admin: User,
    action: str,
    entity_type: str,
    entity_id: UUID | None = None,
    details: dict | None = None,
) -> None:
    """Add an administrative action to the audit log."""

    db.add(
        AuditLog(
            actor_id=admin.id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
        )
    )


def get_user_or_404(
    db: Session,
    user_id: UUID,
    lock: bool = False,
) -> User:
    """Retrieve a user or return HTTP 404."""

    statement = select(User).where(User.id == user_id)

    if lock:
        statement = statement.with_for_update()

    user = db.scalar(statement)

    if user is None:
        raise HTTPException(
            status_code=404,
            detail="User not found.",
        )

    return user


def get_active_admin_count(db: Session) -> int:
    """Count active administrators."""

    return db.scalar(
        select(func.count(User.id)).where(
            User.role == "admin",
            User.status == "active",
        )
    ) or 0


# ==========================================
# FIRST ADMINISTRATOR SETUP
# ==========================================

@router.post(
    "/bootstrap",
    response_model=UserMe,
    status_code=status.HTTP_201_CREATED,
)
def bootstrap_first_admin(
    data: BootstrapAdminRequest,
    bootstrap_token: str = Header(
        alias="X-Admin-Bootstrap-Token",
    ),
    db: Session = Depends(get_db),
):
    """
    Create the first administrator.

    This endpoint works only while no administrator
    account exists. A PostgreSQL advisory lock prevents
    simultaneous bootstrap requests from creating
    multiple initial administrators.
    """

    expected_token = (
        settings.admin_bootstrap_token.get_secret_value()
    )

    if not secrets.compare_digest(
        bootstrap_token,
        expected_token,
    ):
        raise HTTPException(
            status_code=403,
            detail="Invalid administrator setup token.",
        )

    # Serialize first-admin creation.
    db.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": 84720136},
    )

    existing_admin = db.scalar(
        select(User.id).where(User.role == "admin").limit(1)
    )

    if existing_admin is not None:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Administrator setup has already been completed.",
        )

    username = data.username.lower()

    try:
        email = validate_email(
            data.email,
            check_deliverability=False,
        ).normalized.lower()

    except EmailNotValidError as exc:
        db.rollback()

        raise HTTPException(
            status_code=422,
            detail="A valid email address is required.",
        ) from exc

    duplicate = db.scalar(
        select(User.id).where(
            or_(
                func.lower(User.username) == username,
                func.lower(User.email) == email,
            )
        )
    )

    if duplicate is not None:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Username or email is already in use.",
        )

    admin = User(
        username=username,
        email=email,
        password_hash=hash_password(data.password),
        role="admin",
        status="active",
        email_verified=False,
    )

    try:
        db.add(admin)
        db.flush()

        db.add(
            AuditLog(
                actor_id=admin.id,
                action="bootstrap_first_admin",
                entity_type="user",
                entity_id=admin.id,
                details={
                    "username": admin.username,
                },
            )
        )

        db.commit()
        db.refresh(admin)

    except IntegrityError as exc:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Initial administrator could not be created.",
        ) from exc

    return admin


# ==========================================
# DASHBOARD STATISTICS
# ==========================================

@router.get("/dashboard")
def dashboard(
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return high-level Khoster platform statistics."""

    users_total = db.scalar(
        select(func.count(User.id))
    ) or 0

    users_active = db.scalar(
        select(func.count(User.id)).where(
            User.status == "active"
        )
    ) or 0

    users_suspended = db.scalar(
        select(func.count(User.id)).where(
            User.status == "suspended"
        )
    ) or 0

    posts_pending = db.scalar(
        select(func.count(Post.id)).where(
            Post.status == "pending",
            Post.deleted_at.is_(None),
        )
    ) or 0

    posts_published = db.scalar(
        select(func.count(Post.id)).where(
            Post.status == "published",
            Post.deleted_at.is_(None),
        )
    ) or 0

    posts_rejected = db.scalar(
        select(func.count(Post.id)).where(
            Post.status == "rejected",
            Post.deleted_at.is_(None),
        )
    ) or 0

    files_total = db.scalar(
        select(func.count(PostFile.id))
    ) or 0

    storage_bytes = db.scalar(
        select(func.coalesce(func.sum(PostFile.file_size), 0))
        .where(PostFile.status == "available")
    ) or 0

    downloads_total = db.scalar(
        select(func.count(DownloadEvent.id))
    ) or 0

    comments_total = db.scalar(
        select(func.count(Comment.id)).where(
            Comment.deleted_at.is_(None),
            Comment.is_hidden.is_(False),
        )
    ) or 0

    invitations_total = db.scalar(
        select(func.count(Invitation.id))
    ) or 0

    uploads_pending = db.scalar(
        select(func.count(UploadSession.id)).where(
            UploadSession.status.in_([
                "initiated",
                "uploading",
            ])
        )
    ) or 0

    emails_pending = db.scalar(
        select(func.count(EmailOutbox.id)).where(
            EmailOutbox.status.in_([
                "pending",
                "sending",
            ])
        )
    ) or 0

    emails_failed = db.scalar(
        select(func.count(EmailOutbox.id)).where(
            EmailOutbox.status == "failed"
        )
    ) or 0

    return {
        "generated_at": datetime.now(timezone.utc),
        "users": {
            "total": users_total,
            "active": users_active,
            "suspended": users_suspended,
            "active_administrators": get_active_admin_count(db),
        },
        "posts": {
            "pending": posts_pending,
            "published": posts_published,
            "rejected": posts_rejected,
        },
        "files": {
            "total": files_total,
            "available_storage_bytes": storage_bytes,
            "total_downloads": downloads_total,
        },
        "community": {
            "comments": comments_total,
            "invitations_created": invitations_total,
        },
        "operations": {
            "unfinished_uploads": uploads_pending,
            "pending_emails": emails_pending,
            "failed_emails": emails_failed,
        },
    }


# ==========================================
# USER MANAGEMENT
# ==========================================

@router.get(
    "/users",
    response_model=UserListResponse,
)
def list_users(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    search: str | None = Query(
        default=None,
        max_length=150,
    ),
    role: str | None = Query(
        default=None,
        pattern="^(admin|member)$",
    ),
    account_status: str | None = Query(
        default=None,
        alias="status",
        pattern="^(active|suspended)$",
    ),
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Search and paginate registered users."""

    filters = []

    if search:
        term = f"%{search.strip()}%"

        filters.append(
            or_(
                User.username.ilike(term),
                User.email.ilike(term),
                User.display_name.ilike(term),
            )
        )

    if role:
        filters.append(User.role == role)

    if account_status:
        filters.append(User.status == account_status)

    total = db.scalar(
        select(func.count(User.id)).where(*filters)
    ) or 0

    pages = (
        (total + page_size - 1) // page_size
        if total
        else 0
    )

    users = db.scalars(
        select(User)
        .where(*filters)
        .order_by(User.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return UserListResponse(
        items=users,
        pagination=PaginationInfo(
            page=page,
            page_size=page_size,
            total=total,
            pages=pages,
        ),
    )


# ==========================================
# UPDATE USER
# ==========================================

@router.patch("/users/{user_id}")
def update_user(
    user_id: UUID,
    role: str | None = None,
    account_status: str | None = Query(
        default=None,
        alias="status",
    ),
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """
    Change a member's role or account status.

    Only administrators can use this endpoint.

    Prevents:
    - Invalid roles and statuses.
    - Self-demotion.
    - Self-suspension.
    - Removal of the last active administrator.
    """

    if role is None and account_status is None:
        raise HTTPException(
            status_code=400,
            detail="Provide a role or status to update.",
        )

    if role is not None and role not in {"admin", "member"}:
        raise HTTPException(
            status_code=422,
            detail="Invalid user role.",
        )

    if (
        account_status is not None
        and account_status not in {"active", "suspended"}
    ):
        raise HTTPException(
            status_code=422,
            detail="Invalid account status.",
        )

    target = get_user_or_404(
        db,
        user_id,
        lock=True,
    )

    # Do not allow administrators to disable their own access.
    if target.id == admin.id:
        if role == "member" or account_status == "suspended":
            raise HTTPException(
                status_code=409,
                detail="You cannot remove your own administrator access.",
            )

    demoting_active_admin = (
        target.role == "admin"
        and target.status == "active"
        and (
            role == "member"
            or account_status == "suspended"
        )
    )

    if demoting_active_admin:
        # Serialize checks for the last active administrator.
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": 84720137},
        )

        if get_active_admin_count(db) <= 1:
            db.rollback()

            raise HTTPException(
                status_code=409,
                detail="Khoster must retain at least one active administrator.",
            )

    old_role = target.role
    old_status = target.status

    if role is not None:
        target.role = role

    if account_status is not None:
        target.status = account_status

    write_audit(
        db,
        admin,
        "update_user",
        "user",
        target.id,
        {
            "old_role": old_role,
            "new_role": target.role,
            "old_status": old_status,
            "new_status": target.status,
        },
    )

    db.commit()
    db.refresh(target)

    return {
        "message": "User updated successfully.",
        "user": {
            "id": str(target.id),
            "username": target.username,
            "role": target.role,
            "status": target.status,
        },
    }


# ==========================================
# UPLOAD SESSION MANAGEMENT
# ==========================================

@router.get("/uploads")
def list_upload_sessions(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    upload_status: str | None = Query(
        default=None,
        alias="status",
    ),
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """List upload sessions for administrative monitoring."""

    valid_statuses = {
        "initiated",
        "uploading",
        "completed",
        "failed",
        "aborted",
        "expired",
    }

    if (
        upload_status is not None
        and upload_status not in valid_statuses
    ):
        raise HTTPException(
            status_code=422,
            detail="Invalid upload status.",
        )

    filters = []

    if upload_status:
        filters.append(
            UploadSession.status == upload_status
        )

    total = db.scalar(
        select(func.count(UploadSession.id)).where(*filters)
    ) or 0

    uploads = db.scalars(
        select(UploadSession)
        .where(*filters)
        .order_by(UploadSession.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    pages = (
        (total + page_size - 1) // page_size
        if total
        else 0
    )

    return {
        "items": [
            {
                "id": str(item.id),
                "user_id": str(item.user_id),
                "post_id": (
                    str(item.post_id)
                    if item.post_id
                    else None
                ),
                "filename": item.original_filename,
                "file_size": item.file_size,
                "provider": item.provider,
                "status": item.status,
                "created_at": item.created_at,
                "completed_at": item.completed_at,
            }
            for item in uploads
        ],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": pages,
        },
    }


# ==========================================
# ADMIN: ABORT INCOMPLETE UPLOAD
# ==========================================

@router.post("/uploads/{session_id}/abort")
def admin_abort_upload(
    session_id: UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """
    Manually abort an unfinished provider upload.

    Completed published files are never deleted here.
    """

    session = db.scalar(
        select(UploadSession)
        .where(UploadSession.id == session_id)
        .with_for_update()
    )

    if session is None:
        raise HTTPException(
            status_code=404,
            detail="Upload session not found.",
        )

    if session.status in {"completed", "aborted"}:
        raise HTTPException(
            status_code=409,
            detail="This upload session cannot be aborted.",
        )

    if not session.provider_upload_id:
        raise HTTPException(
            status_code=409,
            detail="The provider upload identifier is unavailable.",
        )

    provider = get_storage_provider()

    if provider.name != session.provider:
        raise HTTPException(
            status_code=409,
            detail="The original storage provider is not configured.",
        )

    try:
        provider.abort_multipart_upload(
            session.object_key,
            session.provider_upload_id,
        )

    except StorageError as exc:
        raise HTTPException(
            status_code=502,
            detail="Could not abort the provider upload.",
        ) from exc

    session.status = "aborted"

    write_audit(
        db,
        admin,
        "admin_abort_upload",
        "upload_session",
        session.id,
        {
            "filename": session.original_filename,
            "provider": session.provider,
        },
    )

    db.commit()

    return {
        "message": "Incomplete upload aborted.",
        "session_id": str(session.id),
        "status": session.status,
    }


# ==========================================
# AUDIT LOGS
# ==========================================

@router.get("/audit-logs")
def list_audit_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    action: str | None = Query(
        default=None,
        max_length=100,
    ),
    entity_type: str | None = Query(
        default=None,
        max_length=80,
    ),
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Search and paginate administrative audit records."""

    filters = []

    if action:
        filters.append(
            AuditLog.action == action
        )

    if entity_type:
        filters.append(
            AuditLog.entity_type == entity_type
        )

    total = db.scalar(
        select(func.count(AuditLog.id)).where(*filters)
    ) or 0

    logs = db.scalars(
        select(AuditLog)
        .where(*filters)
        .order_by(AuditLog.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    pages = (
        (total + page_size - 1) // page_size
        if total
        else 0
    )

    return {
        "items": [
            {
                "id": str(item.id),
                "actor_id": (
                    str(item.actor_id)
                    if item.actor_id
                    else None
                ),
                "action": item.action,
                "entity_type": item.entity_type,
                "entity_id": (
                    str(item.entity_id)
                    if item.entity_id
                    else None
                ),
                "details": item.details,
                "created_at": item.created_at,
            }
            for item in logs
        ],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": pages,
        },
    }


# ==========================================
# EMAIL QUEUE STATISTICS
# ==========================================

@router.get("/email-status")
def email_status(
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return the status of queued notification emails."""

    counts = {}

    for queue_status in (
        "pending",
        "sending",
        "sent",
        "failed",
    ):
        counts[queue_status] = db.scalar(
            select(func.count(EmailOutbox.id)).where(
                EmailOutbox.status == queue_status
            )
        ) or 0

    return {
        "email_configured": (
            settings.resend_api_key is not None
            and settings.email_from is not None
        ),
        "counts": counts,
    }
