
"""
Khoster background worker.

Features:
- Database-backed email processing.
- Concurrent worker safety using PostgreSQL row locks.
- Automatic retry with exponential backoff.
- Recovery of abandoned sending jobs.
- Resend email API integration.
- Idempotency keys to reduce duplicate email delivery.
- Safe HTML email rendering.
- Permanent failure handling.
- Graceful worker shutdown.

Run using:
    python -m app.worker
"""

import html
import logging
import time

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import httpx

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models import EmailOutbox


# ==========================================
# LOGGING
# ==========================================

logging.basicConfig(
    level=getattr(
        logging,
        settings.log_level.upper(),
        logging.INFO,
    ),
    format=(
        "%(asctime)s | %(levelname)s | "
        "%(name)s | %(message)s"
    ),
)

logger = logging.getLogger("khoster.worker")


# ==========================================
# WORKER CONFIGURATION
# ==========================================

POLL_INTERVAL_SECONDS = 5
MAX_ATTEMPTS = 8

LEASE_DURATION_SECONDS = 300

REQUEST_TIMEOUT_SECONDS = 20

MAX_RETRY_DELAY_SECONDS = 3600

RESEND_API_URL = "https://api.resend.com/emails"


# ==========================================
# JOB DATA
# ==========================================

@dataclass(frozen=True)
class EmailJob:
    """Detached email job data safe to process outside a session."""

    id: UUID
    recipient: str
    subject: str
    template_name: str
    payload: dict[str, Any]
    attempts: int


# ==========================================
# EMAIL EXCEPTIONS
# ==========================================

class EmailDeliveryError(Exception):
    """Base email delivery exception."""

    def __init__(
        self,
        message: str,
        retryable: bool = True,
        retry_after: int | None = None,
    ):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after


# ==========================================
# EMAIL CONFIGURATION
# ==========================================

def email_is_configured() -> bool:
    """Check whether Resend credentials are configured."""

    return bool(
        settings.resend_api_key
        and settings.resend_api_key.get_secret_value()
        and settings.email_from
    )


# ==========================================
# EMAIL TEMPLATE RENDERING
# ==========================================

def render_email(
    template_name: str,
    payload: dict[str, Any],
) -> tuple[str, str]:
    """
    Render a safe plain-text and HTML email.

    All user-controlled text is HTML-escaped.
    Templates are selected internally rather than
    accepting arbitrary HTML from database records.
    """

    title = str(
        payload.get("title", "Khoster notification")
    )[:180]

    message = str(
        payload.get("message", "You have a new notification.")
    )[:5000]

    safe_title = html.escape(title)
    safe_message = html.escape(message)

    if template_name == "notification":
        text_body = (
            f"{title}\n\n"
            f"{message}\n\n"
            f"Khoster notification"
        )

        html_body = f"""
        <!DOCTYPE html>
        <html lang="en">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport"
                  content="width=device-width, initial-scale=1">
            <title>{safe_title}</title>
        </head>
        <body style="
            margin: 0;
            padding: 32px 16px;
            background: #101114;
            color: #f3f4f6;
            font-family: Arial, sans-serif;
        ">
            <main style="
                max-width: 560px;
                margin: auto;
                padding: 28px;
                background: #1b1d22;
                border-radius: 12px;
            ">
                <h1 style="
                    margin-top: 0;
                    font-size: 24px;
                ">{safe_title}</h1>

                <p style="
                    font-size: 15px;
                    line-height: 1.7;
                    white-space: pre-wrap;
                ">{safe_message}</p>

                <hr style="
                    border: 0;
                    border-top: 1px solid #363943;
                    margin: 28px 0 16px;
                ">

                <p style="
                    color: #9ca3af;
                    font-size: 12px;
                ">
                    This is an automated notification from Khoster.
                </p>
            </main>
        </body>
        </html>
        """

        return text_body, html_body

    raise EmailDeliveryError(
        f"Unsupported email template: {template_name}",
        retryable=False,
    )


# ==========================================
# CLAIM NEXT EMAIL JOB
# ==========================================

def claim_next_email_job() -> EmailJob | None:
    """
    Atomically claim one available email job.

    PostgreSQL SKIP LOCKED allows multiple worker instances
    to process different jobs without selecting the same job.

    A five-minute lease allows abandoned jobs to be recovered
    if a worker crashes after claiming them.
    """

    now = datetime.now(timezone.utc)

    eligible = or_(
        EmailOutbox.status == "pending",

        and_(
            EmailOutbox.status == "failed",
            EmailOutbox.next_attempt_at.is_not(None),
            EmailOutbox.next_attempt_at <= now,
            EmailOutbox.attempts < MAX_ATTEMPTS,
        ),

        and_(
            EmailOutbox.status == "sending",
            EmailOutbox.next_attempt_at.is_not(None),
            EmailOutbox.next_attempt_at <= now,
            EmailOutbox.attempts < MAX_ATTEMPTS,
        ),
    )

    with SessionLocal() as db:
        with db.begin():
            job = db.scalar(
                select(EmailOutbox)
                .where(eligible)
                .order_by(EmailOutbox.created_at.asc())
                .with_for_update(skip_locked=True)
                .limit(1)
            )

            if job is None:
                return None

            job.status = "sending"
            job.attempts += 1

            # next_attempt_at doubles as a worker lease deadline
            # while the job is in the sending state.
            job.next_attempt_at = (
                now + timedelta(
                    seconds=LEASE_DURATION_SECONDS
                )
            )

            detached_job = EmailJob(
                id=job.id,
                recipient=job.recipient,
                subject=job.subject,
                template_name=job.template_name,
                payload=dict(job.payload or {}),
                attempts=job.attempts,
            )

        return detached_job


# ==========================================
# SEND THROUGH RESEND
# ==========================================

def send_email(job: EmailJob) -> None:
    """
    Send one email using the Resend HTTP API.

    The same idempotency key and payload are reused
    when retrying the same database job.
    """

    if not email_is_configured():
        raise EmailDeliveryError(
            "Email provider is not configured.",
            retryable=False,
        )

    text_body, html_body = render_email(
        job.template_name,
        job.payload,
    )

    api_key = (
        settings.resend_api_key.get_secret_value()
    )

    # Keep the request body identical across retries.
    email_payload = {
        "from": settings.email_from,
        "to": [job.recipient],
        "subject": job.subject,
        "text": text_body,
        "html": html_body,
    }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",

        # Repeated attempts for this outbox row use the
        # same key, reducing duplicate delivery risk.
        "Idempotency-Key": str(job.id),
    }

    try:
        with httpx.Client(
            timeout=REQUEST_TIMEOUT_SECONDS,
        ) as client:

            response = client.post(
                RESEND_API_URL,
                json=email_payload,
                headers=headers,
            )

    except httpx.TimeoutException as exc:
        raise EmailDeliveryError(
            "Email provider request timed out."
        ) from exc

    except httpx.RequestError as exc:
        raise EmailDeliveryError(
            "Could not connect to the email provider."
        ) from exc

    if 200 <= response.status_code < 300:
        logger.info(
            "Email job %s delivered successfully.",
            job.id,
        )
        return

    if response.status_code in {
        408,
        409,
        425,
        429,
    } or response.status_code >= 500:

        retry_after = None

        header = response.headers.get("Retry-After")

        if header and header.isdigit():
            retry_after = min(
                int(header),
                MAX_RETRY_DELAY_SECONDS,
            )

        raise EmailDeliveryError(
            f"Temporary email provider error: HTTP {response.status_code}.",
            retryable=True,
            retry_after=retry_after,
        )

    # Invalid API keys, rejected sender domains and invalid
    # request payloads should not be retried indefinitely.
    raise EmailDeliveryError(
        f"Permanent email provider error: HTTP {response.status_code}.",
        retryable=False,
    )


# ==========================================
# COMPLETE EMAIL JOB
# ==========================================

def mark_email_sent(job_id: UUID) -> None:
    """Mark a successfully delivered email as sent."""

    with SessionLocal() as db:
        db.execute(
            update(EmailOutbox)
            .where(
                EmailOutbox.id == job_id,
                EmailOutbox.status == "sending",
            )
            .values(
                status="sent",
                sent_at=datetime.now(timezone.utc),
                next_attempt_at=None,
                last_error=None,
            )
        )

        db.commit()


# ==========================================
# FAILED EMAIL JOB
# ==========================================

def mark_email_failed(
    job: EmailJob,
    error: EmailDeliveryError,
) -> None:
    """
    Mark an email as failed.

    Retryable errors use exponential backoff.
    Permanent errors become terminal failures.
    """

    now = datetime.now(timezone.utc)

    retry_allowed = (
        error.retryable
        and job.attempts < MAX_ATTEMPTS
    )

    if retry_allowed:
        delay = min(
            30 * (2 ** max(0, job.attempts - 1)),
            MAX_RETRY_DELAY_SECONDS,
        )

        if error.retry_after is not None:
            delay = max(delay, error.retry_after)

        next_attempt = now + timedelta(seconds=delay)

    else:
        next_attempt = None

    with SessionLocal() as db:
        db.execute(
            update(EmailOutbox)
            .where(
                EmailOutbox.id == job.id,
                EmailOutbox.status == "sending",
            )
            .values(
                status="failed",
                next_attempt_at=next_attempt,
                last_error=str(error)[:2000],
            )
        )

        db.commit()

    if next_attempt is not None:
        logger.warning(
            "Email job %s failed. Retry scheduled for %s.",
            job.id,
            next_attempt.isoformat(),
        )
    else:
        logger.error(
            "Email job %s permanently failed after %s attempts.",
            job.id,
            job.attempts,
        )


# ==========================================
# PROCESS ONE JOB
# ==========================================

def process_one_job() -> bool:
    """
    Claim and process one email job.

    Returns True when a job was processed or claimed,
    otherwise False when the queue is empty.
    """

    job = claim_next_email_job()

    if job is None:
        return False

    logger.info(
        "Processing email job %s (attempt %s).",
        job.id,
        job.attempts,
    )

    try:
        send_email(job)
        mark_email_sent(job.id)

    except EmailDeliveryError as exc:
        logger.warning(
            "Email job %s could not be delivered: %s",
            job.id,
            exc,
        )

        mark_email_failed(job, exc)

    return True


# ==========================================
# WORKER LOOP
# ==========================================

def run_worker() -> None:
    """
    Continuously process email jobs.

    The worker remains alive when the database or
    email provider temporarily becomes unavailable.
    """

    logger.info("Khoster background worker started.")

    if not email_is_configured():
        logger.warning(
            "Email credentials are not configured. "
            "Email jobs will remain queued."
        )

    while True:
        try:
            if not email_is_configured():
                time.sleep(POLL_INTERVAL_SECONDS)
                continue

            processed = process_one_job()

            if not processed:
                time.sleep(POLL_INTERVAL_SECONDS)

        except KeyboardInterrupt:
            logger.info("Khoster worker shutting down.")
            break

        except SQLAlchemyError:
            logger.exception(
                "Database error while processing email queue."
            )
            time.sleep(POLL_INTERVAL_SECONDS)

        except Exception:
            logger.exception(
                "Unexpected background worker error."
            )
            time.sleep(POLL_INTERVAL_SECONDS)


# ==========================================
# MODULE ENTRY POINT
# ==========================================

if __name__ == "__main__":
    run_worker()
