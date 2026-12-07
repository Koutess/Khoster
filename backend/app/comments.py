
"""
Khoster comment management.

Features:
- View comments on published posts.
- Create comments as authenticated members.
- Paginated comment history.
- Delete your own comments.
- Administrator comment moderation.
- In-app notifications for new comments.
- Administrative audit logging.
"""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.dependencies import get_current_admin, get_current_user
from app.models import (
    AuditLog,
    Comment,
    Notification,
    Post,
    User,
)
from app.schemas import (
    AdminCommentUpdateRequest,
    CommentCreateRequest,
    CommentListResponse,
    CommentOut,
    PaginationInfo,
)


# ==========================================
# ROUTERS
# ==========================================

router = APIRouter(
    prefix="/api/v1/posts",
    tags=["Comments"],
)

admin_router = APIRouter(
    prefix="/api/v1/admin/comments",
    tags=["Admin - Comments"],
)


# ==========================================
# HELPERS
# ==========================================

def get_public_post(
    db: Session,
    post_id: UUID,
) -> Post:
    """Find a publicly available post."""

    post = db.scalar(
        select(Post).where(
            Post.id == post_id,
            Post.status == "published",
            Post.deleted_at.is_(None),
        )
    )

    if post is None:
        raise HTTPException(
            status_code=404,
            detail="Post not found.",
        )

    return post


def get_comment_query():
    """Build a comment query with author information."""

    return select(Comment).options(
        selectinload(Comment.author),
    )


def create_audit_log(
    db: Session,
    admin: User,
    action: str,
    comment: Comment,
) -> None:
    """Record an administrator moderation action."""

    db.add(
        AuditLog(
            actor_id=admin.id,
            action=action,
            entity_type="comment",
            entity_id=comment.id,
            details={
                "post_id": str(comment.post_id),
                "author_id": (
                    str(comment.author_id)
                    if comment.author_id
                    else None
                ),
            },
        )
    )


# ==========================================
# LIST POST COMMENTS
# ==========================================

@router.get(
    "/{post_id}/comments",
    response_model=CommentListResponse,
)
def list_comments(
    post_id: UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """
    Return visible comments on a published post.

    Comments are displayed oldest first.
    """

    get_public_post(db, post_id)

    filters = [
        Comment.post_id == post_id,
        Comment.is_hidden.is_(False),
        Comment.deleted_at.is_(None),
    ]

    total = db.scalar(
        select(func.count(Comment.id)).where(*filters)
    ) or 0

    pages = (
        (total + page_size - 1) // page_size
        if total
        else 0
    )

    comments = db.scalars(
        get_comment_query()
        .where(*filters)
        .order_by(Comment.created_at.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).unique().all()

    return CommentListResponse(
        items=comments,
        pagination=PaginationInfo(
            page=page,
            page_size=page_size,
            total=total,
            pages=pages,
        ),
    )


# ==========================================
# CREATE COMMENT
# ==========================================

@router.post(
    "/{post_id}/comments",
    response_model=CommentOut,
    status_code=201,
)
def create_comment(
    post_id: UUID,
    data: CommentCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Create a comment on a published post.

    The post author receives an in-app notification
    when another member comments on their post.
    """

    post = get_public_post(db, post_id)

    body = data.body.strip()

    if not body:
        raise HTTPException(
            status_code=400,
            detail="Comment cannot be empty.",
        )

    comment = Comment(
        post_id=post.id,
        author_id=current_user.id,
        body=body,
    )

    db.add(comment)
    db.flush()

    # Notify the post author, unless they wrote the comment.
    if (
        post.author_id is not None
        and post.author_id != current_user.id
    ):
        db.add(
            Notification(
                user_id=post.author_id,
                notification_type="new_comment",
                title="New comment",
                message=(
                    f"{current_user.username} commented "
                    f"on your post: {post.title}"
                ),
                payload={
                    "post_id": str(post.id),
                    "comment_id": str(comment.id),
                    "post_slug": post.slug,
                },
            )
        )

    db.commit()

    return db.scalar(
        get_comment_query().where(
            Comment.id == comment.id
        )
    )


# ==========================================
# DELETE OWN COMMENT
# ==========================================

@router.delete(
    "/{post_id}/comments/{comment_id}",
)
def delete_own_comment(
    post_id: UUID,
    comment_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Delete a member's own comment.

    Uses soft deletion to preserve database history.
    """

    comment = db.scalar(
        select(Comment)
        .where(
            Comment.id == comment_id,
            Comment.post_id == post_id,
            Comment.deleted_at.is_(None),
        )
        .with_for_update()
    )

    if comment is None:
        raise HTTPException(
            status_code=404,
            detail="Comment not found.",
        )

    if comment.author_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="You can only delete your own comments.",
        )

    comment.deleted_at = datetime.now(timezone.utc)

    db.commit()

    return {
        "message": "Comment deleted successfully."
    }


# ==========================================
# ADMIN: HIDE OR RESTORE COMMENT
# ==========================================

@admin_router.patch(
    "/{comment_id}",
)
def moderate_comment(
    comment_id: UUID,
    data: AdminCommentUpdateRequest,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """
    Hide or restore a comment.

    Hidden comments are not visible publicly.
    """

    comment = db.scalar(
        select(Comment)
        .where(
            Comment.id == comment_id,
            Comment.deleted_at.is_(None),
        )
        .with_for_update()
    )

    if comment is None:
        raise HTTPException(
            status_code=404,
            detail="Comment not found.",
        )

    old_status = comment.is_hidden
    comment.is_hidden = data.is_hidden

    create_audit_log(
        db,
        admin,
        (
            "hide_comment"
            if data.is_hidden
            else "restore_comment"
        ),
        comment,
    )

    db.commit()

    return {
        "message": (
            "Comment hidden successfully."
            if data.is_hidden
            else "Comment restored successfully."
        ),
        "comment_id": str(comment.id),
        "previously_hidden": old_status,
        "is_hidden": comment.is_hidden,
    }


# ==========================================
# ADMIN: DELETE COMMENT
# ==========================================

@admin_router.delete(
    "/{comment_id}",
)
def admin_delete_comment(
    comment_id: UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Allow administrators to remove a comment."""

    comment = db.scalar(
        select(Comment)
        .where(
            Comment.id == comment_id,
            Comment.deleted_at.is_(None),
        )
        .with_for_update()
    )

    if comment is None:
        raise HTTPException(
            status_code=404,
            detail="Comment not found.",
        )

    comment.deleted_at = datetime.now(timezone.utc)

    create_audit_log(
        db,
        admin,
        "delete_comment",
        comment,
    )

    db.commit()

    return {
        "message": "Comment removed successfully."
    }
