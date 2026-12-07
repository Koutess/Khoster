
"""
Khoster post management and moderation.

Features:
- Create pending posts.
- Public post browsing and search.
- Automatic featured downloads.
- Category and tag filtering.
- Post detail pages.
- Member-owned post deletion.
- Administrator editing and moderation.
- Category management.
- Administrative audit logging.
"""

import re
import unicodedata

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.dependencies import get_current_admin, get_current_user
from app.models import (
    AuditLog,
    Category,
    Post,
    Tag,
    User,
)
from app.schemas import (
    AdminPostOut,
    AdminPostUpdateRequest,
    CategoryCreateRequest,
    CategoryOut,
    CategoryUpdateRequest,
    ModerationRejectRequest,
    PaginationInfo,
    PostCreateRequest,
    PostListResponse,
    PostOut,
)


# ==========================================
# ROUTERS
# ==========================================

router = APIRouter(
    prefix="/api/v1/posts",
    tags=["Posts"],
)

admin_router = APIRouter(
    prefix="/api/v1/admin",
    tags=["Administration"],
)


# ==========================================
# HELPERS
# ==========================================

def slugify(value: str) -> str:
    """Convert text into a URL-friendly slug."""

    normalized = unicodedata.normalize("NFKD", value)
    normalized = normalized.encode("ascii", "ignore").decode("ascii")
    normalized = normalized.lower()

    slug = re.sub(r"[^a-z0-9]+", "-", normalized)
    slug = slug.strip("-")

    return slug[:180] or "post"


def unique_post_slug(db: Session, title: str) -> str:
    """Generate a unique post slug."""

    base = slugify(title)
    candidate = base
    counter = 2

    while db.scalar(
        select(Post.id).where(Post.slug == candidate)
    ) is not None:
        candidate = f"{base}-{counter}"
        counter += 1

    return candidate


def get_post_query():
    """Build a post query with its related data preloaded."""

    return select(Post).options(
        selectinload(Post.author),
        selectinload(Post.category),
        selectinload(Post.tags),
        selectinload(Post.files),
        selectinload(Post.images),
    )


def write_audit_log(
    db: Session,
    actor_id: UUID,
    action: str,
    entity_type: str,
    entity_id: UUID | None,
    details: dict | None = None,
) -> None:
    """Record an administrative action."""

    db.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
        )
    )


def assign_tags(
    db: Session,
    post: Post,
    tag_names: list[str],
) -> None:
    """Create missing tags and attach them to a post."""

    normalized_names = list(
        dict.fromkeys(
            name.strip().lower()
            for name in tag_names
            if name.strip()
        )
    )

    tags = []

    for name in normalized_names:
        tag = db.scalar(
            select(Tag).where(
                func.lower(Tag.name) == name
            )
        )

        if tag is None:
            base_slug = slugify(name)[:60]
            candidate = base_slug
            counter = 2

            while db.scalar(
                select(Tag.id).where(
                    Tag.slug == candidate
                )
            ) is not None:
                candidate = f"{base_slug}-{counter}"
                counter += 1

            tag = Tag(
                name=name[:50],
                slug=candidate,
            )

            db.add(tag)
            db.flush()

        tags.append(tag)

    post.tags = tags


def get_category_or_404(
    db: Session,
    category_id: UUID,
) -> Category:
    """Find a category or return HTTP 404."""

    category = db.get(Category, category_id)

    if category is None:
        raise HTTPException(
            status_code=404,
            detail="Category not found.",
        )

    return category


def paginate(
    db: Session,
    statement,
    page: int,
    page_size: int,
) -> tuple[list[Post], PaginationInfo]:
    """Execute a distinct, paginated post query."""

    count_statement = (
        select(func.count(func.distinct(Post.id)))
        .select_from(Post)
    )

    # Reuse the filters from the original query.
    count_statement = count_statement.where(
        *statement._where_criteria
    )

    total = db.scalar(count_statement) or 0

    pages = (
        (total + page_size - 1) // page_size
        if total
        else 0
    )

    items = db.scalars(
        statement
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).unique().all()

    return items, PaginationInfo(
        page=page,
        page_size=page_size,
        total=total,
        pages=pages,
    )


# ==========================================
# PUBLIC POST BROWSING
# ==========================================

@router.get(
    "",
    response_model=PostListResponse,
)
def list_posts(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    search: str | None = Query(default=None, max_length=150),
    category: str | None = Query(default=None, max_length=100),
    tag: str | None = Query(default=None, max_length=60),
    post_type: str | None = Query(default=None),
    sort_by: str = Query(
        default="newest",
        pattern="^(newest|oldest|popular|title)$",
    ),
    db: Session = Depends(get_db),
):
    """
    Browse published posts.

    Supports text search, categories, tags, post types
    and sorting.
    """

    statement = get_post_query().where(
        Post.status == "published",
        Post.deleted_at.is_(None),
    )

    if search:
        term = f"%{search.strip()}%"

        statement = statement.where(
            or_(
                Post.title.ilike(term),
                Post.description.ilike(term),
            )
        )

    if category:
        statement = statement.where(
            Post.category.has(
                Category.slug == category.lower()
            )
        )

    if tag:
        statement = statement.where(
            Post.tags.any(
                Tag.slug == tag.lower()
            )
        )

    if post_type:
        if post_type not in {
            "download",
            "external_link",
            "announcement",
            "text",
        }:
            raise HTTPException(
                status_code=400,
                detail="Invalid post type.",
            )

        statement = statement.where(
            Post.post_type == post_type
        )

    if sort_by == "oldest":
        statement = statement.order_by(
            Post.published_at.asc(),
            Post.created_at.asc(),
        )

    elif sort_by == "popular":
        statement = statement.order_by(
            Post.download_count.desc(),
            Post.view_count.desc(),
            Post.published_at.desc(),
        )

    elif sort_by == "title":
        statement = statement.order_by(
            Post.title.asc()
        )

    else:
        statement = statement.order_by(
            Post.published_at.desc(),
            Post.created_at.desc(),
        )

    items, pagination = paginate(
        db,
        statement,
        page,
        page_size,
    )

    return PostListResponse(
        items=items,
        pagination=pagination,
    )


# ==========================================
# AUTOMATIC FEATURED DOWNLOADS
# ==========================================

@router.get(
    "/featured",
    response_model=list[PostOut],
)
def featured_downloads(
    limit: int = Query(default=8, ge=1, le=20),
    db: Session = Depends(get_db),
):
    """
    Return automatically selected featured downloads.

    There is no manual administrator pinning feature.
    Selection uses download activity and recency.
    """

    return db.scalars(
        get_post_query()
        .where(
            Post.status == "published",
            Post.deleted_at.is_(None),
            Post.post_type == "download",
        )
        .order_by(
            Post.download_count.desc(),
            Post.published_at.desc(),
        )
        .limit(limit)
    ).unique().all()


# ==========================================
# CREATE POST
# ==========================================

@router.post(
    "",
    response_model=PostOut,
    status_code=status.HTTP_201_CREATED,
)
def create_post(
    data: PostCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Create a new pending community post.

    Every member submission requires administrator approval.
    """

    if data.post_type == "external_link" and not data.external_url:
        raise HTTPException(
            status_code=400,
            detail="External link posts require a URL.",
        )

    if data.post_type != "external_link" and data.external_url:
        raise HTTPException(
            status_code=400,
            detail="Only external link posts can contain an external URL.",
        )

    category = None

    if data.category_id is not None:
        category = get_category_or_404(
            db,
            data.category_id,
        )

    post = Post(
        author_id=current_user.id,
        category_id=category.id if category else None,
        title=data.title,
        slug=unique_post_slug(db, data.title),
        description=data.description,
        post_type=data.post_type,
        external_url=data.external_url,
        status="pending",
    )

    try:
        db.add(post)
        db.flush()

        assign_tags(
            db,
            post,
            data.tags,
        )

        db.commit()
        db.refresh(post)

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="The post could not be created.",
        )

    return db.scalar(
        get_post_query().where(Post.id == post.id)
    )


# ==========================================
# POST DETAILS
# ==========================================

@router.get(
    "/{slug}",
    response_model=PostOut,
)
def get_post(
    slug: str,
    db: Session = Depends(get_db),
):
    """Return one publicly published post."""

    post = db.scalar(
        get_post_query().where(
            Post.slug == slug,
            Post.status == "published",
            Post.deleted_at.is_(None),
        )
    )

    if post is None:
        raise HTTPException(
            status_code=404,
            detail="Post not found.",
        )

    # Record the view.
    db.query(Post).filter(
        Post.id == post.id
    ).update(
        {
            Post.view_count: Post.view_count + 1
        },
        synchronize_session=False,
    )

    db.commit()

    db.refresh(post)

    return post


# ==========================================
# DELETE OWN POST
# ==========================================

@router.delete(
    "/{post_id}",
    status_code=status.HTTP_200_OK,
)
def delete_own_post(
    post_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Delete a member's own post.

    Members cannot delete another member's posts.
    Published posts are soft-deleted.
    """

    post = db.scalar(
        select(Post)
        .where(
            Post.id == post_id,
            Post.deleted_at.is_(None),
        )
        .with_for_update()
    )

    if post is None:
        raise HTTPException(
            status_code=404,
            detail="Post not found.",
        )

    if post.author_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="You can only delete your own posts.",
        )

    post.deleted_at = datetime.now(timezone.utc)

    db.commit()

    return {
        "message": "Post deleted successfully."
    }


# ==========================================
# PUBLIC CATEGORIES
# ==========================================

@router.get(
    "/categories/list",
    response_model=list[CategoryOut],
)
def list_categories(
    db: Session = Depends(get_db),
):
    """Return all categories."""

    return db.scalars(
        select(Category).order_by(Category.name.asc())
    ).all()


# ==========================================
# ADMIN: MODERATION QUEUE
# ==========================================

@admin_router.get(
    "/posts/queue",
    response_model=list[AdminPostOut],
)
def moderation_queue(
    limit: int = Query(default=50, ge=1, le=100),
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return pending posts awaiting administrator review."""

    return db.scalars(
        get_post_query()
        .where(
            Post.status == "pending",
            Post.deleted_at.is_(None),
        )
        .order_by(Post.created_at.asc())
        .limit(limit)
    ).unique().all()


# ==========================================
# ADMIN: EDIT PENDING POST
# ==========================================

@admin_router.patch(
    "/posts/{post_id}",
    response_model=AdminPostOut,
)
def admin_edit_pending_post(
    post_id: UUID,
    data: AdminPostUpdateRequest,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """
    Allow administrators to edit pending posts.

    Published posts are not edited through this route.
    """

    post = db.scalar(
        select(Post)
        .where(
            Post.id == post_id,
            Post.deleted_at.is_(None),
        )
        .with_for_update()
    )

    if post is None:
        raise HTTPException(
            status_code=404,
            detail="Post not found.",
        )

    if post.status != "pending":
        raise HTTPException(
            status_code=409,
            detail="Only pending posts can be edited here.",
        )

    updates = data.model_dump(
        exclude_unset=True,
        exclude_none=True,
    )

    if "category_id" in updates:
        category = get_category_or_404(
            db,
            updates.pop("category_id"),
        )

        post.category_id = category.id

    if "tags" in updates:
        assign_tags(
            db,
            post,
            updates.pop("tags"),
        )

    for field, value in updates.items():
        setattr(post, field, value)

    if (
        post.post_type == "external_link"
        and not post.external_url
    ):
        raise HTTPException(
            status_code=400,
            detail="External link posts require a URL.",
        )

    write_audit_log(
        db,
        admin.id,
        "edit_pending_post",
        "post",
        post.id,
        {"updated_fields": list(data.model_dump(exclude_unset=True))},
    )

    db.commit()

    return db.scalar(
        get_post_query().where(Post.id == post.id)
    )


# ==========================================
# ADMIN: APPROVE POST
# ==========================================

@admin_router.post(
    "/posts/{post_id}/approve",
    response_model=AdminPostOut,
)
def approve_post(
    post_id: UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Approve a pending post and publish it."""

    post = db.scalar(
        select(Post)
        .where(
            Post.id == post_id,
            Post.deleted_at.is_(None),
        )
        .with_for_update()
    )

    if post is None:
        raise HTTPException(
            status_code=404,
            detail="Post not found.",
        )

    if post.status != "pending":
        raise HTTPException(
            status_code=409,
            detail="Only pending posts can be approved.",
        )

    if post.post_type == "download" and not post.files:
        raise HTTPException(
            status_code=400,
            detail="A download post must contain at least one uploaded file.",
        )

    if post.post_type == "external_link" and not post.external_url:
        raise HTTPException(
            status_code=400,
            detail="External link posts require a URL.",
        )

    now = datetime.now(timezone.utc)

    post.status = "published"
    post.published_at = now
    post.reviewed_at = now
    post.reviewed_by_id = admin.id
    post.rejection_reason = None

    write_audit_log(
        db,
        admin.id,
        "approve_post",
        "post",
        post.id,
    )

    db.commit()

    return db.scalar(
        get_post_query().where(Post.id == post.id)
    )


# ==========================================
# ADMIN: REJECT POST
# ==========================================

@admin_router.post(
    "/posts/{post_id}/reject",
    response_model=AdminPostOut,
)
def reject_post(
    post_id: UUID,
    data: ModerationRejectRequest,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Reject a pending post and record the reason."""

    post = db.scalar(
        select(Post)
        .where(
            Post.id == post_id,
            Post.deleted_at.is_(None),
        )
        .with_for_update()
    )

    if post is None:
        raise HTTPException(
            status_code=404,
            detail="Post not found.",
        )

    if post.status != "pending":
        raise HTTPException(
            status_code=409,
            detail="Only pending posts can be rejected.",
        )

    now = datetime.now(timezone.utc)

    post.status = "rejected"
    post.rejection_reason = data.reason
    post.reviewed_at = now
    post.reviewed_by_id = admin.id

    write_audit_log(
        db,
        admin.id,
        "reject_post",
        "post",
        post.id,
        {"reason": data.reason},
    )

    db.commit()

    return db.scalar(
        get_post_query().where(Post.id == post.id)
    )


# ==========================================
# ADMIN: CATEGORY MANAGEMENT
# ==========================================

@admin_router.post(
    "/categories",
    response_model=CategoryOut,
    status_code=status.HTTP_201_CREATED,
)
def create_category(
    data: CategoryCreateRequest,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Create a category."""

    category = Category(
        name=data.name,
        slug=data.slug,
        description=data.description,
    )

    db.add(category)

    try:
        db.flush()

        write_audit_log(
            db,
            admin.id,
            "create_category",
            "category",
            category.id,
        )

        db.commit()
        db.refresh(category)

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Category name or slug already exists.",
        )

    return category


@admin_router.patch(
    "/categories/{category_id}",
    response_model=CategoryOut,
)
def update_category(
    category_id: UUID,
    data: CategoryUpdateRequest,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Update an existing category."""

    category = db.scalar(
        select(Category)
        .where(Category.id == category_id)
        .with_for_update()
    )

    if category is None:
        raise HTTPException(
            status_code=404,
            detail="Category not found.",
        )

    updates = data.model_dump(
        exclude_unset=True,
        exclude_none=True,
    )

    if not updates:
        raise HTTPException(
            status_code=400,
            detail="No category changes were provided.",
        )

    for field, value in updates.items():
        setattr(category, field, value)

    try:
        write_audit_log(
            db,
            admin.id,
            "update_category",
            "category",
            category.id,
            {"updated_fields": list(updates.keys())},
        )

        db.commit()
        db.refresh(category)

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Category name or slug already exists.",
        )

    return category


@admin_router.delete(
    "/categories/{category_id}",
)
def delete_category(
    category_id: UUID,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Delete a category without deleting its posts."""

    category = db.get(Category, category_id)

    if category is None:
        raise HTTPException(
            status_code=404,
            detail="Category not found.",
        )

    write_audit_log(
        db,
        admin.id,
        "delete_category",
        "category",
        category.id,
        {"name": category.name},
    )

    db.delete(category)
    db.commit()

    return {
        "message": "Category deleted successfully."
    }
