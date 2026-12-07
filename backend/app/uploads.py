
"""
Khoster upload management.

Features:
- Authenticated upload initialization.
- Provider-native multipart uploads.
- Short-lived presigned part URLs.
- Upload-session status and recovery information.
- Multipart completion and file-size verification.
- Attachment to member-owned pending download posts.
- Upload cancellation.
- Storage object cleanup if database finalization fails.

The browser transfers file data directly to storage.
The backend never needs to proxy the entire file.
"""

import math
import uuid

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Post, PostFile, UploadSession, User
from app.schemas import (
    CompletedUploadPart,
    UploadCompleteRequest,
    UploadInitRequest,
    UploadPartSignRequest,
)
from app.storage import (
    CompletedPart,
    StorageError,
    get_storage_provider,
)


# ==========================================
# ROUTER
# ==========================================

router = APIRouter(
    prefix="/api/v1/uploads",
    tags=["Uploads"],
)


# ==========================================
# UPLOAD LIMITS
# ==========================================

MIB = 1024 * 1024
TIB = 1024 ** 4
GIB = 1024 ** 3

# S3-compatible multipart constraints.
MIN_PART_SIZE = 8 * MIB
DEFAULT_PART_SIZE = 64 * MIB
MAX_PART_SIZE = 5 * GIB
MAX_PARTS = 10000
MAX_OBJECT_SIZE = 5 * TIB

# Presigned URLs should be short-lived.
PART_URL_EXPIRY_SECONDS = 3600


# ==========================================
# PART LAYOUT
# ==========================================

def calculate_part_layout(file_size: int) -> tuple[int, int]:
    """
    Calculate a multipart part size and total part count.

    Uses 64 MiB parts by default and increases the part size
    when needed to stay within the S3 10,000-part limit.
    """

    if file_size <= 0:
        raise HTTPException(
            status_code=400,
            detail="File size must be greater than zero.",
        )

    if file_size > MAX_OBJECT_SIZE:
        raise HTTPException(
            status_code=413,
            detail="The selected storage provider's object-size limit was exceeded.",
        )

    required_size = math.ceil(file_size / MAX_PARTS)

    part_size = max(
        DEFAULT_PART_SIZE,
        required_size,
    )

    # Round up to a whole MiB.
    part_size = math.ceil(part_size / MIB) * MIB

    if part_size > MAX_PART_SIZE:
        raise HTTPException(
            status_code=413,
            detail="The file exceeds the supported multipart limits.",
        )

    part_count = math.ceil(file_size / part_size)

    if part_count > MAX_PARTS:
        raise HTTPException(
            status_code=413,
            detail="Too many multipart upload parts.",
        )

    return part_size, part_count


# ==========================================
# OWNED PENDING POST
# ==========================================

def get_owned_pending_download_post(
    db: Session,
    user_id: UUID,
    post_id: UUID,
    lock: bool = False,
) -> Post:
    """
    Verify that a member owns a pending download post.

    Uploads cannot be attached to another member's post,
    a published post or an unrelated post type.
    """

    statement = select(Post).where(
        Post.id == post_id,
        Post.author_id == user_id,
        Post.status == "pending",
        Post.post_type == "download",
        Post.deleted_at.is_(None),
    )

    if lock:
        statement = statement.with_for_update()

    post = db.scalar(statement)

    if post is None:
        raise HTTPException(
            status_code=404,
            detail="Pending download post not found.",
        )

    return post


# ==========================================
# OWNED UPLOAD SESSION
# ==========================================

def get_owned_upload_session(
    db: Session,
    session_id: UUID,
    user_id: UUID,
    lock: bool = False,
) -> UploadSession:
    """Find an upload session belonging to the current user."""

    statement = select(UploadSession).where(
        UploadSession.id == session_id,
        UploadSession.user_id == user_id,
    )

    if lock:
        statement = statement.with_for_update()

    session = db.scalar(statement)

    if session is None:
        raise HTTPException(
            status_code=404,
            detail="Upload session not found.",
        )

    return session


# ==========================================
# INITIALIZE UPLOAD
# ==========================================

@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
)
def initialize_upload(
    data: UploadInitRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Initialize a multipart upload.

    A pending download post is required before attaching
    an uploaded file.
    """

    if data.post_id is None:
        raise HTTPException(
            status_code=400,
            detail="Create a pending download post before uploading files.",
        )

    get_owned_pending_download_post(
        db,
        current_user.id,
        data.post_id,
    )

    part_size, part_count = calculate_part_layout(
        data.file_size
    )

    # Never use the original filename as an object key.
    object_key = (
        f"users/{current_user.id}/"
        f"uploads/{uuid.uuid4().hex}"
    )

    provider = get_storage_provider()

    try:
        upload = provider.initialize_multipart_upload(
            object_key=object_key,
            content_type=(
                data.content_type or "application/octet-stream"
            ),
        )

        session = UploadSession(
            user_id=current_user.id,
            post_id=data.post_id,
            provider=upload.provider,
            provider_upload_id=upload.upload_id,
            object_key=object_key,
            original_filename=data.original_filename,
            content_type=data.content_type,
            file_size=data.file_size,
            status="uploading",
            completed_parts=[],
        )

        db.add(session)
        db.commit()
        db.refresh(session)

    except StorageError as exc:
        db.rollback()

        raise HTTPException(
            status_code=502,
            detail="Could not initialize the storage upload.",
        ) from exc

    except SQLAlchemyError as exc:
        db.rollback()

        # If the provider upload was created but the session
        # could not be saved, attempt to abort it.
        if "upload" in locals():
            try:
                provider.abort_multipart_upload(
                    object_key,
                    upload.upload_id,
                )
            except StorageError:
                pass

        raise HTTPException(
            status_code=500,
            detail="Could not save the upload session.",
        ) from exc

    return {
        "session_id": str(session.id),
        "provider": session.provider,
        "object_key": session.object_key,
        "status": session.status,
        "part_size_bytes": part_size,
        "total_parts": part_count,
        "part_url_expiry_seconds": PART_URL_EXPIRY_SECONDS,
    }


# ==========================================
# GENERATE PART URLS
# ==========================================

@router.post(
    "/{session_id}/parts",
)
def sign_upload_parts(
    session_id: UUID,
    data: UploadPartSignRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Generate presigned URLs for selected multipart parts.

    Only the owner of an active session can request URLs.
    """

    session = get_owned_upload_session(
        db,
        session_id,
        current_user.id,
    )

    if session.status != "uploading":
        raise HTTPException(
            status_code=409,
            detail="This upload session is not active.",
        )

    if not session.provider_upload_id:
        raise HTTPException(
            status_code=409,
            detail="The provider upload session is unavailable.",
        )

    if session.post_id is None:
        raise HTTPException(
            status_code=409,
            detail="The upload is not attached to a post.",
        )

    get_owned_pending_download_post(
        db,
        current_user.id,
        session.post_id,
    )

    part_size, total_parts = calculate_part_layout(
        session.file_size
    )

    requested_parts = data.part_numbers

    if any(number > total_parts for number in requested_parts):
        raise HTTPException(
            status_code=400,
            detail="A requested part number exceeds the upload size.",
        )

    provider = get_storage_provider()

    if provider.name != session.provider:
        raise HTTPException(
            status_code=409,
            detail="The configured storage provider has changed.",
        )

    urls = []

    try:
        for part_number in requested_parts:
            result = provider.generate_part_upload_url(
                object_key=session.object_key,
                upload_id=session.provider_upload_id,
                part_number=part_number,
                expires_in=PART_URL_EXPIRY_SECONDS,
            )

            urls.append({
                "part_number": result.part_number,
                "upload_url": result.upload_url,
            })

    except StorageError as exc:
        raise HTTPException(
            status_code=502,
            detail="Could not generate upload URLs.",
        ) from exc

    return {
        "session_id": str(session.id),
        "part_size_bytes": part_size,
        "total_parts": total_parts,
        "parts": urls,
    }


# ==========================================
# UPLOAD SESSION STATUS AND RECOVERY
# ==========================================

@router.get(
    "/{session_id}",
)
def get_upload_status(
    session_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Return upload-session information to its owner.

    The browser can persist the session ID and uploaded
    part ETags locally to support interruption recovery.
    """

    session = get_owned_upload_session(
        db,
        session_id,
        current_user.id,
    )

    part_size, total_parts = calculate_part_layout(
        session.file_size
    )

    return {
        "session_id": str(session.id),
        "post_id": (
            str(session.post_id)
            if session.post_id
            else None
        ),
        "original_filename": session.original_filename,
        "file_size": session.file_size,
        "provider": session.provider,
        "status": session.status,
        "part_size_bytes": part_size,
        "total_parts": total_parts,
        "completed_parts": session.completed_parts,
        "created_at": session.created_at,
        "completed_at": session.completed_at,
    }


# ==========================================
# COMPLETE UPLOAD
# ==========================================

@router.post(
    "/{session_id}/complete",
)
def complete_upload(
    session_id: UUID,
    data: UploadCompleteRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Complete a multipart upload and attach the file
    to its member-owned pending download post.

    Object size is checked against the originally declared
    upload size before a PostFile record is created.
    """

    session = get_owned_upload_session(
        db,
        session_id,
        current_user.id,
        lock=True,
    )

    if session.status != "uploading":
        raise HTTPException(
            status_code=409,
            detail="This upload session cannot be completed.",
        )

    if not session.provider_upload_id:
        raise HTTPException(
            status_code=409,
            detail="The provider upload session is unavailable.",
        )

    if session.post_id is None:
        raise HTTPException(
            status_code=409,
            detail="The upload is not attached to a post.",
        )

    post = get_owned_pending_download_post(
        db,
        current_user.id,
        session.post_id,
        lock=True,
    )

    part_size, total_parts = calculate_part_layout(
        session.file_size
    )

    submitted_parts = sorted(
        data.parts,
        key=lambda part: part.part_number,
    )

    expected_numbers = list(
        range(1, total_parts + 1)
    )

    supplied_numbers = [
        part.part_number
        for part in submitted_parts
    ]

    if supplied_numbers != expected_numbers:
        raise HTTPException(
            status_code=400,
            detail="All upload parts must be supplied in order.",
        )

    provider = get_storage_provider()

    if provider.name != session.provider:
        raise HTTPException(
            status_code=409,
            detail="The configured storage provider has changed.",
        )

    completed_parts = [
        CompletedPart(
            part_number=part.part_number,
            etag=part.etag,
        )
        for part in submitted_parts
    ]

    try:
        # The provider validates its own ETags and part data.
        provider.complete_multipart_upload(
            object_key=session.object_key,
            upload_id=session.provider_upload_id,
            parts=completed_parts,
        )

        # Retrieve actual object metadata from storage.
        object_info = provider.get_object_info(
            session.object_key
        )

    except StorageError as exc:
        raise HTTPException(
            status_code=502,
            detail="The storage provider could not complete the upload.",
        ) from exc

    # Never trust the file size reported by the browser.
    if object_info.file_size != session.file_size:
        try:
            provider.delete_object(session.object_key)
        except StorageError:
            pass

        session.status = "failed"
        db.commit()

        raise HTTPException(
            status_code=422,
            detail="Uploaded file size does not match the declared size.",
        )

    post_file = PostFile(
        post_id=post.id,
        original_filename=session.original_filename,
        object_key=session.object_key,
        storage_provider=session.provider,
        content_type=object_info.content_type,
        file_size=object_info.file_size,
        sha256=None,
        status="available",
    )

    now = datetime.now(timezone.utc)

    session.status = "completed"
    session.completed_at = now
    session.completed_parts = [
        {
            "part_number": part.part_number,
            "etag": part.etag,
        }
        for part in completed_parts
    ]

    db.add(post_file)

    try:
        db.commit()
        db.refresh(post_file)

    except SQLAlchemyError as exc:
        db.rollback()

        # Avoid leaving an orphaned public attachment.
        try:
            provider.delete_object(session.object_key)
        except StorageError:
            pass

        raise HTTPException(
            status_code=500,
            detail="The upload completed but could not be attached to the post.",
        ) from exc

    return {
        "message": "File uploaded successfully.",
        "session_id": str(session.id),
        "file_id": str(post_file.id),
        "filename": post_file.original_filename,
        "file_size": post_file.file_size,
        "post_id": str(post.id),
        "post_status": post.status,
    }


# ==========================================
# ABORT UPLOAD
# ==========================================

@router.post(
    "/{session_id}/abort",
)
def abort_upload(
    session_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Abort an unfinished upload owned by the current user.

    Completed files are never deleted by this endpoint.
    """

    session = get_owned_upload_session(
        db,
        session_id,
        current_user.id,
        lock=True,
    )

    if session.status == "completed":
        raise HTTPException(
            status_code=409,
            detail="Completed uploads cannot be aborted.",
        )

    if session.status == "aborted":
        return {
            "message": "Upload is already aborted."
        }

    if session.status != "uploading":
        raise HTTPException(
            status_code=409,
            detail="This upload session cannot be aborted.",
        )

    provider = get_storage_provider()

    if (
        provider.name != session.provider
        or not session.provider_upload_id
    ):
        raise HTTPException(
            status_code=409,
            detail="The original storage upload is unavailable.",
        )

    try:
        provider.abort_multipart_upload(
            object_key=session.object_key,
            upload_id=session.provider_upload_id,
        )

    except StorageError as exc:
        raise HTTPException(
            status_code=502,
            detail="Could not abort the provider upload.",
        ) from exc

    session.status = "aborted"
    db.commit()

    return {
        "message": "Upload aborted successfully."
    }
