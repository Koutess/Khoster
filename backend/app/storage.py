
"""
Khoster storage infrastructure.

Provides a provider-independent storage interface
and an S3-compatible implementation.

Compatible with:
- MinIO
- Amazon S3
- Cloudflare R2
- Other S3-compatible providers

All storage credentials remain on the backend.
"""

from dataclasses import dataclass
from typing import Protocol
from urllib.parse import quote

import boto3

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.config import settings


# ==========================================
# STORAGE ERRORS
# ==========================================

class StorageError(Exception):
    """Raised when a storage operation fails."""


class StorageObjectNotFound(StorageError):
    """Raised when a requested storage object does not exist."""


# ==========================================
# STORAGE DATA STRUCTURES
# ==========================================

@dataclass(frozen=True)
class StorageObjectInfo:
    """Metadata describing a stored object."""

    object_key: str
    file_size: int
    content_type: str | None
    etag: str | None
    last_modified: object | None


@dataclass(frozen=True)
class MultipartUploadInfo:
    """Information about an initialized multipart upload."""

    upload_id: str
    object_key: str
    provider: str


@dataclass(frozen=True)
class UploadPartInfo:
    """Information needed to upload one multipart part."""

    part_number: int
    upload_url: str


@dataclass(frozen=True)
class CompletedPart:
    """Provider-reported information about an uploaded part."""

    part_number: int
    etag: str


# ==========================================
# STORAGE PROVIDER INTERFACE
# ==========================================

class StorageProvider(Protocol):
    """
    Common interface for Khoster storage providers.

    Alternative storage providers should implement
    these operations before being enabled.
    """

    name: str

    def initialize_multipart_upload(
        self,
        object_key: str,
        content_type: str | None = None,
    ) -> MultipartUploadInfo:
        ...

    def generate_part_upload_url(
        self,
        object_key: str,
        upload_id: str,
        part_number: int,
        expires_in: int = 3600,
    ) -> UploadPartInfo:
        ...

    def complete_multipart_upload(
        self,
        object_key: str,
        upload_id: str,
        parts: list[CompletedPart],
    ) -> StorageObjectInfo:
        ...

    def abort_multipart_upload(
        self,
        object_key: str,
        upload_id: str,
    ) -> None:
        ...

    def get_object_info(
        self,
        object_key: str,
    ) -> StorageObjectInfo:
        ...

    def generate_download_url(
        self,
        object_key: str,
        expires_in: int = 3600,
        filename: str | None = None,
    ) -> str:
        ...

    def delete_object(self, object_key: str) -> None:
        ...


# ==========================================
# OBJECT KEY VALIDATION
# ==========================================

def validate_object_key(object_key: str) -> str:
    """
    Validate internally generated storage object keys.

    Object keys must be relative and cannot contain
    path traversal sequences or backslashes.
    """

    if not isinstance(object_key, str):
        raise StorageError("Invalid storage object key.")

    if not object_key or len(object_key) > 1024:
        raise StorageError("Invalid storage object key.")

    if (
        object_key.startswith("/")
        or "\\" in object_key
        or "\x00" in object_key
    ):
        raise StorageError("Invalid storage object key.")

    segments = object_key.split("/")

    if any(segment in {"", ".", ".."} for segment in segments):
        raise StorageError("Invalid storage object key.")

    return object_key


# ==========================================
# S3-COMPATIBLE STORAGE PROVIDER
# ==========================================

class S3Storage:
    """
    S3-compatible storage implementation.

    Intended for private object storage. Browser uploads
    use presigned URLs and never receive storage credentials.
    """

    name = "s3"

    def __init__(self):
        self.bucket = settings.s3_bucket

        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=(
                settings.s3_secret_access_key.get_secret_value()
            ),
            config=Config(
                signature_version="s3v4",
                s3={
                    "addressing_style": "path",
                },
                retries={
                    "max_attempts": 3,
                    "mode": "standard",
                },
                connect_timeout=10,
                read_timeout=60,
            ),
        )

    # ======================================
    # ERROR TRANSLATION
    # ======================================

    @staticmethod
    def _raise_storage_error(
        operation: str,
        exc: Exception,
    ) -> None:
        """Translate provider errors into safe application errors."""

        if isinstance(exc, ClientError):
            error_code = exc.response.get(
                "Error", {}
            ).get("Code", "")

            if error_code in {
                "NoSuchKey",
                "NoSuchUpload",
                "404",
                "NotFound",
            }:
                raise StorageObjectNotFound(
                    f"Storage object not found during {operation}."
                ) from exc

        raise StorageError(
            f"Storage operation failed: {operation}."
        ) from exc

    # ======================================
    # INITIALIZE MULTIPART UPLOAD
    # ======================================

    def initialize_multipart_upload(
        self,
        object_key: str,
        content_type: str | None = None,
    ) -> MultipartUploadInfo:
        """Create a provider-native multipart upload."""

        object_key = validate_object_key(object_key)

        params = {
            "Bucket": self.bucket,
            "Key": object_key,
        }

        if content_type:
            params["ContentType"] = content_type

        try:
            response = self.client.create_multipart_upload(
                **params
            )

            return MultipartUploadInfo(
                upload_id=response["UploadId"],
                object_key=object_key,
                provider=self.name,
            )

        except (ClientError, BotoCoreError) as exc:
            self._raise_storage_error(
                "initialize multipart upload",
                exc,
            )

    # ======================================
    # GENERATE PART UPLOAD URL
    # ======================================

    def generate_part_upload_url(
        self,
        object_key: str,
        upload_id: str,
        part_number: int,
        expires_in: int = 3600,
    ) -> UploadPartInfo:
        """
        Generate a short-lived URL for uploading one part.

        Upload URLs grant access only to the specified
        object, upload session and part number.
        """

        object_key = validate_object_key(object_key)

        if not upload_id:
            raise StorageError("Missing multipart upload ID.")

        if not 1 <= part_number <= 10000:
            raise StorageError("Invalid multipart part number.")

        expires_in = max(60, min(expires_in, 3600))

        try:
            url = self.client.generate_presigned_url(
                ClientMethod="upload_part",
                Params={
                    "Bucket": self.bucket,
                    "Key": object_key,
                    "UploadId": upload_id,
                    "PartNumber": part_number,
                },
                ExpiresIn=expires_in,
            )

            return UploadPartInfo(
                part_number=part_number,
                upload_url=url,
            )

        except (ClientError, BotoCoreError) as exc:
            self._raise_storage_error(
                "generate multipart part URL",
                exc,
            )

    # ======================================
    # COMPLETE MULTIPART UPLOAD
    # ======================================

    def complete_multipart_upload(
        self,
        object_key: str,
        upload_id: str,
        parts: list[CompletedPart],
    ) -> StorageObjectInfo:
        """
        Complete a multipart upload.

        Requires the ETags reported by the storage
        provider for all successfully uploaded parts.
        """

        object_key = validate_object_key(object_key)

        if not upload_id:
            raise StorageError("Missing multipart upload ID.")

        if not parts or len(parts) > 10000:
            raise StorageError("Invalid multipart part list.")

        ordered_parts = sorted(
            parts,
            key=lambda part: part.part_number,
        )

        numbers = [
            part.part_number
            for part in ordered_parts
        ]

        if len(set(numbers)) != len(numbers):
            raise StorageError("Duplicate multipart part numbers.")

        if any(number < 1 or number > 10000 for number in numbers):
            raise StorageError("Invalid multipart part number.")

        provider_parts = []

        for part in ordered_parts:
            etag = part.etag.strip()

            if not etag or len(etag) > 512:
                raise StorageError("Invalid multipart ETag.")

            provider_parts.append({
                "PartNumber": part.part_number,
                "ETag": etag,
            })

        try:
            self.client.complete_multipart_upload(
                Bucket=self.bucket,
                Key=object_key,
                UploadId=upload_id,
                MultipartUpload={
                    "Parts": provider_parts,
                },
            )

            return self.get_object_info(object_key)

        except (ClientError, BotoCoreError) as exc:
            self._raise_storage_error(
                "complete multipart upload",
                exc,
            )

    # ======================================
    # ABORT MULTIPART UPLOAD
    # ======================================

    def abort_multipart_upload(
        self,
        object_key: str,
        upload_id: str,
    ) -> None:
        """Abort an unfinished multipart upload."""

        object_key = validate_object_key(object_key)

        if not upload_id:
            raise StorageError("Missing multipart upload ID.")

        try:
            self.client.abort_multipart_upload(
                Bucket=self.bucket,
                Key=object_key,
                UploadId=upload_id,
            )

        except ClientError as exc:
            error_code = exc.response.get(
                "Error", {}
            ).get("Code", "")

            if error_code in {
                "NoSuchUpload",
                "404",
            }:
                return

            self._raise_storage_error(
                "abort multipart upload",
                exc,
            )

        except BotoCoreError as exc:
            self._raise_storage_error(
                "abort multipart upload",
                exc,
            )

    # ======================================
    # GET OBJECT METADATA
    # ======================================

    def get_object_info(
        self,
        object_key: str,
    ) -> StorageObjectInfo:
        """Retrieve metadata for a stored object."""

        object_key = validate_object_key(object_key)

        try:
            response = self.client.head_object(
                Bucket=self.bucket,
                Key=object_key,
            )

            return StorageObjectInfo(
                object_key=object_key,
                file_size=response["ContentLength"],
                content_type=response.get("ContentType"),
                etag=response.get("ETag"),
                last_modified=response.get("LastModified"),
            )

        except (ClientError, BotoCoreError) as exc:
            self._raise_storage_error(
                "get object metadata",
                exc,
            )

    # ======================================
    # GENERATE DOWNLOAD URL
    # ======================================

    def generate_download_url(
        self,
        object_key: str,
        expires_in: int = 3600,
        filename: str | None = None,
    ) -> str:
        """
        Generate a temporary download URL.

        Download links are generated on the backend.
        Storage credentials are never sent to the browser.
        """

        object_key = validate_object_key(object_key)

        expires_in = max(60, min(expires_in, 3600))

        params = {
            "Bucket": self.bucket,
            "Key": object_key,
        }

        if filename:
            safe_filename = filename.replace(
                "\r", ""
            ).replace("\n", "")

            encoded_filename = quote(
                safe_filename,
                safe="",
            )

            params["ResponseContentDisposition"] = (
                f"attachment; filename*=UTF-8''{encoded_filename}"
            )

        try:
            return self.client.generate_presigned_url(
                ClientMethod="get_object",
                Params=params,
                ExpiresIn=expires_in,
            )

        except (ClientError, BotoCoreError) as exc:
            self._raise_storage_error(
                "generate download URL",
                exc,
            )

    # ======================================
    # DELETE OBJECT
    # ======================================

    def delete_object(self, object_key: str) -> None:
        """Delete a stored object."""

        object_key = validate_object_key(object_key)

        try:
            self.client.delete_object(
                Bucket=self.bucket,
                Key=object_key,
            )

        except (ClientError, BotoCoreError) as exc:
            self._raise_storage_error(
                "delete object",
                exc,
            )

    # ======================================
    # COPY OBJECT
    # ======================================

    def copy_object(
        self,
        source_key: str,
        destination_key: str,
    ) -> StorageObjectInfo:
        """
        Copy an object within the same provider and bucket.

        Useful for reorganizing files and certain migration
        operations. Cross-provider migration is handled
        by a separate migration service.
        """

        source_key = validate_object_key(source_key)
        destination_key = validate_object_key(destination_key)

        try:
            self.client.copy_object(
                Bucket=self.bucket,
                Key=destination_key,
                CopySource={
                    "Bucket": self.bucket,
                    "Key": source_key,
                },
            )

            return self.get_object_info(destination_key)

        except (ClientError, BotoCoreError) as exc:
            self._raise_storage_error(
                "copy object",
                exc,
            )


# ==========================================
# STORAGE PROVIDER FACTORY
# ==========================================

def get_storage_provider() -> StorageProvider:
    """
    Return the configured storage provider.

    Unsupported providers fail explicitly rather than
    silently sending files to the wrong service.
    """

    provider = settings.storage_provider.lower()

    if provider in {"s3", "minio", "r2"}:
        return S3Storage()

    raise StorageError(
        f"Storage provider '{provider}' is not implemented."
    )


# ==========================================
# SHARED STORAGE INSTANCE
# ==========================================

storage = get_storage_provider()
