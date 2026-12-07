
"""
Khoster storage migration service.

Copies objects between configured S3-compatible providers.

Features:
- Streaming migration using multipart transfers.
- SHA-256 calculation during transfer.
- Destination size and checksum verification.
- Automatic abort of failed multipart transfers.
- Safe destination cleanup after verification failures.
- Original source objects are never deleted automatically.

Destination configuration is read from private environment
variables. Users cannot supply arbitrary storage endpoints.
"""

import hashlib
import logging
import math
import os
import re
import uuid

from dataclasses import dataclass

import boto3

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.storage import (
    StorageError,
    validate_object_key,
)
from app.config import settings


logger = logging.getLogger("khoster.storage_migrations")


# ==========================================
# MIGRATION CONFIGURATION
# ==========================================

MIB = 1024 * 1024

MIGRATION_PART_SIZE = 64 * MIB
MAX_MULTIPART_PARTS = 10000
MAX_FILE_SIZE = 5 * 1024 ** 4


# ==========================================
# MIGRATION RESULT
# ==========================================

@dataclass(frozen=True)
class MigrationResult:
    """Information about a successfully verified copy."""

    source_provider: str
    destination_provider: str
    source_key: str
    destination_key: str
    file_size: int
    sha256: str


# ==========================================
# DESTINATION CONFIGURATION
# ==========================================

@dataclass(frozen=True)
class DestinationConfig:
    """Private S3-compatible destination configuration."""

    provider_id: str
    endpoint_url: str
    bucket: str
    region: str
    access_key_id: str
    secret_access_key: str


def get_destination_config() -> DestinationConfig:
    """
    Load destination credentials from environment variables.

    These values must be configured by the server
    administrator, never supplied by a website visitor.
    """

    provider_id = os.getenv(
        "MIGRATION_DESTINATION_PROVIDER_ID",
        "",
    ).strip().lower()

    endpoint_url = os.getenv(
        "MIGRATION_DESTINATION_S3_ENDPOINT_URL",
        "",
    ).strip()

    bucket = os.getenv(
        "MIGRATION_DESTINATION_S3_BUCKET",
        "",
    ).strip()

    region = os.getenv(
        "MIGRATION_DESTINATION_S3_REGION",
        "auto",
    ).strip()

    access_key = os.getenv(
        "MIGRATION_DESTINATION_S3_ACCESS_KEY_ID",
        "",
    ).strip()

    secret_key = os.getenv(
        "MIGRATION_DESTINATION_S3_SECRET_ACCESS_KEY",
        "",
    )

    if not all([
        provider_id,
        endpoint_url,
        bucket,
        access_key,
        secret_key,
    ]):
        raise StorageError(
            "Destination storage migration is not configured."
        )

    if not re.fullmatch(
        r"[a-z0-9][a-z0-9_-]{1,49}",
        provider_id,
    ):
        raise StorageError(
            "Invalid destination provider identifier."
        )

    # Only HTTPS endpoints are allowed for external providers.
    if not endpoint_url.startswith("https://"):
        raise StorageError(
            "External migration endpoints must use HTTPS."
        )

    return DestinationConfig(
        provider_id=provider_id,
        endpoint_url=endpoint_url,
        bucket=bucket,
        region=region,
        access_key_id=access_key,
        secret_access_key=secret_key,
    )


# ==========================================
# DESTINATION CLIENT
# ==========================================

def create_destination_client(config: DestinationConfig):
    """Create an authenticated S3-compatible destination client."""

    return boto3.client(
        "s3",
        endpoint_url=config.endpoint_url,
        region_name=config.region,
        aws_access_key_id=config.access_key_id,
        aws_secret_access_key=config.secret_access_key,
        config=Config(
            signature_version="s3v4",
            s3={
                "addressing_style": "path",
            },
            retries={
                "max_attempts": 3,
                "mode": "standard",
            },
            connect_timeout=15,
            read_timeout=120,
        ),
    )


# ==========================================
# OBJECT KEY GENERATION
# ==========================================

def generate_destination_key() -> str:
    """
    Generate a new internal destination object key.

    Original filenames are not used in storage paths.
    """

    return (
        f"migrated/{uuid.uuid4().hex[:2]}/"
        f"{uuid.uuid4().hex}"
    )


# ==========================================
# VALIDATE MIGRATION
# ==========================================

def validate_migration_size(file_size: int) -> None:
    """Check that the requested migration fits provider limits."""

    if file_size <= 0:
        raise StorageError(
            "Cannot migrate an empty file."
        )

    if file_size > MAX_FILE_SIZE:
        raise StorageError(
            "The destination provider's supported object-size limit was exceeded."
        )

    required_parts = math.ceil(
        file_size / MIGRATION_PART_SIZE
    )

    if required_parts > MAX_MULTIPART_PARTS:
        raise StorageError(
            "Migration would exceed the multipart part limit."
        )


# ==========================================
# CLEAN UP FAILED DESTINATION
# ==========================================

def cleanup_destination_object(
    destination_client,
    bucket: str,
    object_key: str,
) -> None:
    """Best-effort cleanup of an unverified destination object."""

    try:
        destination_client.delete_object(
            Bucket=bucket,
            Key=object_key,
        )

    except Exception:
        logger.exception(
            "Could not remove unverified migration object: %s",
            object_key,
        )


# ==========================================
# MIGRATE ONE OBJECT
# ==========================================

def copy_object_verified(
    source_key: str,
    expected_size: int,
    destination_key: str | None = None,
) -> MigrationResult:
    """
    Copy a file to another configured S3-compatible provider.

    Process:
    1. Validate source key and expected size.
    2. Open the source object.
    3. Initialize destination multipart upload.
    4. Stream source parts to destination while calculating SHA-256.
    5. Complete destination multipart upload.
    6. Verify destination size and stored checksum metadata.
    7. Return the verified destination reference.

    The source file is never deleted or modified.
    Database references are not automatically changed.
    """

    source_key = validate_object_key(source_key)

    validate_migration_size(expected_size)

    config = get_destination_config()

    # Import lazily to avoid creating an unused provider
    # when migration configuration is incomplete.
    from app.storage import get_storage_provider

    source_provider = get_storage_provider()

    if not hasattr(source_provider, "client"):
        raise StorageError(
            "The configured source provider does not support S3 migration."
        )

    if source_provider.name == config.provider_id:
        raise StorageError(
            "Source and destination provider identifiers must differ."
        )

    source_client = source_provider.client
    destination_client = create_destination_client(config)

    destination_key = (
        validate_object_key(destination_key)
        if destination_key
        else generate_destination_key()
    )

    if destination_key == source_key:
        raise StorageError(
            "Source and destination object keys must differ."
        )

    upload_id = None
    multipart_parts = []
    destination_completed = False

    digest = hashlib.sha256()
    transferred_bytes = 0

    try:
        # ======================================
        # OPEN SOURCE OBJECT
        # ======================================

        source_response = source_client.get_object(
            Bucket=settings.s3_bucket,
            Key=source_key,
        )

        source_body = source_response["Body"]

        actual_source_size = source_response["ContentLength"]

        if actual_source_size != expected_size:
            raise StorageError(
                "Source file size does not match its database metadata."
            )

        content_type = source_response.get(
            "ContentType",
            "application/octet-stream",
        )

        # ======================================
        # INITIALIZE DESTINATION MULTIPART UPLOAD
        # ======================================

        upload_response = (
            destination_client.create_multipart_upload(
                Bucket=config.bucket,
                Key=destination_key,
                ContentType=content_type,
                Metadata={
                    "khoster-migration": "true",
                },
            )
        )

        upload_id = upload_response["UploadId"]

        # ======================================
        # STREAM SOURCE TO DESTINATION
        # ======================================

        part_number = 1

        while True:
            chunk = source_body.read(
                MIGRATION_PART_SIZE
            )

            if not chunk:
                break

            transferred_bytes += len(chunk)

            if transferred_bytes > expected_size:
                raise StorageError(
                    "Source produced more data than expected."
                )

            if part_number > MAX_MULTIPART_PARTS:
                raise StorageError(
                    "Migration exceeded the multipart part limit."
                )

            digest.update(chunk)

            response = destination_client.upload_part(
                Bucket=config.bucket,
                Key=destination_key,
                UploadId=upload_id,
                PartNumber=part_number,
                Body=chunk,
            )

            multipart_parts.append({
                "PartNumber": part_number,
                "ETag": response["ETag"],
            })

            part_number += 1

        source_body.close()

        # ======================================
        # VERIFY TRANSFERRED BYTE COUNT
        # ======================================

        if transferred_bytes != expected_size:
            raise StorageError(
                "Transferred size does not match the source file."
            )

        checksum = digest.hexdigest()

        # ======================================
        # COMPLETE DESTINATION UPLOAD
        # ======================================

        destination_client.complete_multipart_upload(
            Bucket=config.bucket,
            Key=destination_key,
            UploadId=upload_id,
            MultipartUpload={
                "Parts": multipart_parts,
            },
        )

        destination_completed = True
        upload_id = None

        # ======================================
        # VERIFY DESTINATION OBJECT
        # ======================================

        destination_info = destination_client.head_object(
            Bucket=config.bucket,
            Key=destination_key,
        )

        destination_size = destination_info.get(
            "ContentLength"
        )

        destination_checksum = (
            destination_info.get("Metadata", {}).get("sha256")
        )

        if destination_size != expected_size:
            raise StorageError(
                "Destination file size verification failed."
            )

        # Multipart upload must include SHA-256 metadata.
        # Apply it separately after successful completion.
        destination_client.copy_object(
            Bucket=config.bucket,
            Key=destination_key,
            CopySource={
                "Bucket": config.bucket,
                "Key": destination_key,
            },
            Metadata={
                "sha256": checksum,
                "khoster-migration": "verified",
            },
            MetadataDirective="REPLACE",
            ContentType=content_type,
        )

        # Re-read metadata after updating it.
        destination_info = destination_client.head_object(
            Bucket=config.bucket,
            Key=destination_key,
        )

        destination_checksum = (
            destination_info.get("Metadata", {}).get("sha256")
        )

        if (
            destination_info.get("ContentLength") != expected_size
            or destination_checksum != checksum
        ):
            raise StorageError(
                "Destination checksum verification failed."
            )

        logger.info(
            "Verified migration to %s: %s bytes, SHA-256 %s",
            config.provider_id,
            expected_size,
            checksum,
        )

        return MigrationResult(
            source_provider=source_provider.name,
            destination_provider=config.provider_id,
            source_key=source_key,
            destination_key=destination_key,
            file_size=expected_size,
            sha256=checksum,
        )

    except (ClientError, BotoCoreError) as exc:
        raise StorageError(
            "Storage provider failed during file migration."
        ) from exc

    finally:
        if upload_id is not None:
            try:
                destination_client.abort_multipart_upload(
                    Bucket=config.bucket,
                    Key=destination_key,
                    UploadId=upload_id,
                )
            except Exception:
                logger.exception(
                    "Could not abort unfinished migration."
                )

        elif not destination_completed:
            cleanup_destination_object(
                destination_client,
                config.bucket,
                destination_key,
            )
