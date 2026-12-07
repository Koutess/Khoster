
"""
Khoster download management.

Features:
- Public downloads for approved posts.
- Secure, temporary provider download URLs.
- File availability verification.
- Download statistics.
- Download event history.
- Automatic handling of missing storage objects.

Files are downloaded directly from the storage provider.
Large files are never routed through the FastAPI server.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import DownloadEvent, Post, PostFile
from app.schemas import DownloadURLResponse
from app.storage import (
    StorageError,
    StorageObjectNotFound,
    get_storage_provider,
)


# ==========================================
# ROUTER
# ==========================================

router = APIRouter(
    prefix="/api/v1/downloads",
    tags=["Downloads"],
)


# ==========================================
# DOWNLOAD CONFIGURATION
# ==========================================

DOWNLOAD_URL_EXPIRY = 900


# ==========================================
# CREATE DOWNLOAD LINK
# ==========================================

@router.get(
    "/{file_id}",
    response_model=DownloadURLResponse,
)
def create_download_link(
    file_id: UUID,
    response: Response,
    db: Session = Depends(get_db),
):
    """
    Generate a temporary download URL for a public file.

    Only files attached to approved, publicly available
    download posts can be downloaded.

    Download statistics are recorded after the provider
    successfully generates the temporary URL.
    """

    # Prevent browsers and proxies from caching signed URLs.
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"

    # ======================================
    # FIND AND LOCK FILE
    # ======================================

    post_file = db.scalar(
        select(PostFile)
        .where(
            PostFile.id == file_id,
            PostFile.status == "available",
        )
        .with_for_update()
    )

    if post_file is None:
        raise HTTPException(
            status_code=404,
            detail="Download not found or unavailable.",
        )

    # ======================================
    # VERIFY PUBLISHED POST
    # ======================================

    post = db.scalar(
        select(Post)
        .where(
            Post.id == post_file.post_id,
            Post.status == "published",
            Post.deleted_at.is_(None),
            Post.post_type == "download",
        )
        .with_for_update()
    )

    if post is None:
        raise HTTPException(
            status_code=404,
            detail="Download not found or unavailable.",
        )

    # ======================================
    # VERIFY STORAGE PROVIDER
    # ======================================

    try:
        provider = get_storage_provider()

    except StorageError as exc:
        raise HTTPException(
            status_code=503,
            detail="Download storage is temporarily unavailable.",
        ) from exc

    # Never silently retrieve a file using the wrong provider.
    if provider.name != post_file.storage_provider:
        raise HTTPException(
            status_code=503,
            detail="The original storage provider is unavailable.",
        )

    # ======================================
    # VERIFY ACTUAL STORAGE OBJECT
    # ======================================

    try:
        object_info = provider.get_object_info(
            post_file.object_key
        )

    except StorageObjectNotFound as exc:
        post_file.status = "unavailable"
        db.commit()

        raise HTTPException(
            status_code=404,
            detail="This file is temporarily unavailable.",
        ) from exc

    except StorageError as exc:
        raise HTTPException(
            status_code=503,
            detail="Could not verify the stored file.",
        ) from exc

    # ======================================
    # VERIFY FILE SIZE
    # ======================================

    if object_info.file_size != post_file.file_size:
        post_file.status = "integrity_error"
        db.commit()

        raise HTTPException(
            status_code=503,
            detail="File integrity verification failed.",
        )

    # ======================================
    # GENERATE TEMPORARY DOWNLOAD URL
    # ======================================

    try:
        download_url = provider.generate_download_url(
            object_key=post_file.object_key,
            expires_in=DOWNLOAD_URL_EXPIRY,
            filename=post_file.original_filename,
        )

    except StorageObjectNotFound as exc:
        post_file.status = "unavailable"
        db.commit()

        raise HTTPException(
            status_code=404,
            detail="This file is temporarily unavailable.",
        ) from exc

    except StorageError as exc:
        raise HTTPException(
            status_code=503,
            detail="Could not generate the download link.",
        ) from exc

    # ======================================
    # RECORD DOWNLOAD STATISTICS
    # ======================================

    now = datetime.now(timezone.utc)

    post_file.download_count += 1
    post.download_count += 1

    db.add(
        DownloadEvent(
            post_id=post.id,
            file_id=post_file.id,
            user_id=None,
            created_at=now,
        )
    )

    try:
        db.commit()

    except SQLAlchemyError as exc:
        db.rollback()

        raise HTTPException(
            status_code=500,
            detail="Could not record the download.",
        ) from exc

    # ======================================
    # RETURN DOWNLOAD INFORMATION
    # ======================================

    expires_at = now + timedelta(
        seconds=DOWNLOAD_URL_EXPIRY
    )

    return DownloadURLResponse(
        download_url=download_url,
        expires_at=expires_at,
        filename=post_file.original_filename,
    )
