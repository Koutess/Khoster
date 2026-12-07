
"""
Khoster notification system.

Features:
- In-app notification creation.
- Notification history.
- Unread notification counts.
- Mark individual notifications as read.
- Mark all notifications as read.
- Optional email delivery through a database-backed outbox.

Emails are queued for the background worker.
They are never sent directly during an API request.
"""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_user
from app.models import EmailOutbox, Notification, User
from app.schemas import NotificationOut


# ==========================================
# ROUTER
# ==========================================

router = APIRouter(
    prefix="/api/v1/notifications",
    tags=["Notifications"],
)


# ==========================================
# NOTIFICATION CREATION
# ==========================================

def create_notification(
    db: Session,
    user: User,
    notification_type: str,
    title: str,
    message: str,
    payload: dict[str, Any] | None = None,
    send_email: bool = True,
) -> Notification:
    """
    Create an in-app notification.

    When email delivery is configured and the user's
    email is verified, an email job is added to the
    database outbox.

    The caller is responsible for committing the
    surrounding database transaction.
    """

    safe_payload = payload or {}

    notification = Notification(
        user_id=user.id,
        notification_type=notification_type,
        title=title[:180],
        message=message,
        payload=safe_payload,
    )

    db.add(notification)
    db.flush()

    email_configured = (
        settings.resend_api_key is not None
        and settings.email_from is not None
    )

    if (
        send_email
        and email_configured
        and user.email_verified
    ):
        email_job = EmailOutbox(
            recipient=user.email,
            subject=title[:255],
            template_name="notification",
            payload={
                "notification_type": notification_type,
                "title": title,
                "message": message,
                "payload": safe_payload,
                "user_id": str(user.id),
            },
            status="pending",
        )

        db.add(email_job)

    return notification


# ==========================================
# UNREAD NOTIFICATION COUNT
# ==========================================

@router.get(
    "/unread-count",
)
def get_unread_count(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return the number of unread notifications."""

    count = db.scalar(
        select(func.count(Notification.id)).where(
            Notification.user_id == current_user.id,
            Notification.read_at.is_(None),
        )
    ) or 0

    return {
        "unread_count": count,
    }


# ==========================================
# NOTIFICATION HISTORY
# ==========================================

@router.get(
    "",
)
def list_notifications(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    unread_only: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Return the authenticated user's notifications.

    Supports pagination and filtering to unread entries.
    """

    filters = [
        Notification.user_id == current_user.id,
    ]

    if unread_only:
        filters.append(
            Notification.read_at.is_(None)
        )

    total = db.scalar(
        select(func.count(Notification.id)).where(*filters)
    ) or 0

    unread_count = db.scalar(
        select(func.count(Notification.id)).where(
            Notification.user_id == current_user.id,
            Notification.read_at.is_(None),
        )
    ) or 0

    pages = (
        (total + page_size - 1) // page_size
        if total
        else 0
    )

    notifications = db.scalars(
        select(Notification)
        .where(*filters)
        .order_by(Notification.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return {
        "items": [
            NotificationOut.model_validate(item).model_dump(mode="json")
            for item in notifications
        ],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": pages,
        },
        "unread_count": unread_count,
    }


# ==========================================
# MARK ONE NOTIFICATION AS READ
# ==========================================

@router.post(
    "/{notification_id}/read",
)
def mark_notification_read(
    notification_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark one of the current user's notifications as read."""

    notification = db.scalar(
        select(Notification)
        .where(
            Notification.id == notification_id,
            Notification.user_id == current_user.id,
        )
        .with_for_update()
    )

    if notification is None:
        raise HTTPException(
            status_code=404,
            detail="Notification not found.",
        )

    if notification.read_at is None:
        notification.read_at = datetime.now(timezone.utc)
        db.commit()

    return {
        "message": "Notification marked as read.",
        "notification_id": str(notification.id),
        "read_at": notification.read_at,
    }


# ==========================================
# MARK ALL NOTIFICATIONS AS READ
# ==========================================

@router.post(
    "/read-all",
)
def mark_all_notifications_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark all unread notifications as read."""

    now = datetime.now(timezone.utc)

    result = db.execute(
        update(Notification)
        .where(
            Notification.user_id == current_user.id,
            Notification.read_at.is_(None),
        )
        .values(read_at=now)
    )

    db.commit()

    return {
        "message": "All notifications marked as read.",
        "updated_count": result.rowcount or 0,
    }


# ==========================================
# DELETE ONE NOTIFICATION
# ==========================================

@router.delete(
    "/{notification_id}",
)
def delete_notification(
    notification_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete one notification belonging to the current user."""

    notification = db.scalar(
        select(Notification)
        .where(
            Notification.id == notification_id,
            Notification.user_id == current_user.id,
        )
    )

    if notification is None:
        raise HTTPException(
            status_code=404,
            detail="Notification not found.",
        )

    db.delete(notification)
    db.commit()

    return {
        "message": "Notification deleted.",
    }


# ==========================================
# CLEAR NOTIFICATION HISTORY
# ==========================================

@router.delete(
    "",
)
def clear_notifications(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete all notifications belonging to the current user."""

    result = db.execute(
        Notification.__table__.delete().where(
            Notification.user_id == current_user.id
        )
    )

    db.commit()

    return {
        "message": "Notification history cleared.",
        "deleted_count": result.rowcount or 0,
    }
