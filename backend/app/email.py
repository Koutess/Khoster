
"""
Khoster email templates.

Provides reusable HTML and plain-text email templates.

Supported templates:
- notification
- invitation
- post_approved
- post_rejected
- email_verification
- password_reset

Sending is handled separately by the background worker.
"""

import html
import re

from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from app.config import settings


# ==========================================
# EMAIL RESULT
# ==========================================

@dataclass(frozen=True)
class RenderedEmail:
    """Rendered email ready for delivery."""

    subject: str
    text: str
    html: str


# ==========================================
# TEXT HELPERS
# ==========================================

def clean_text(value: object, max_length: int = 5000) -> str:
    """Convert input into safe, bounded plain text."""

    if value is None:
        return ""

    return str(value).strip()[:max_length]


def escape_html(value: object) -> str:
    """Escape user-controlled values before HTML insertion."""

    return html.escape(clean_text(value))


def normalize_base_url() -> str:
    """
    Return the configured public website URL.

    Only HTTP and HTTPS URLs are accepted.
    """

    parsed = urlsplit(settings.public_site_url)

    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Invalid public website URL configuration.")

    return settings.public_site_url.rstrip("/")


def create_site_link(path: str) -> str:
    """Create a link on the configured Khoster website."""

    if not path.startswith("/") or path.startswith("//"):
        raise ValueError("Invalid internal email link.")

    return normalize_base_url() + path


def safe_token(value: object) -> str:
    """Validate and URL-encode an email action token."""

    token = clean_text(value, 512)

    if not token or not re.fullmatch(
        r"[A-Za-z0-9._~-]+",
        token,
    ):
        raise ValueError("Invalid email action token.")

    return quote(token, safe="")


# ==========================================
# HTML EMAIL LAYOUT
# ==========================================

def html_layout(title: str, content: str) -> str:
    """Create the shared Khoster HTML email layout."""

    safe_title = escape_html(title)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_title}</title>
</head>
<body style="
  margin:0;
  padding:32px 16px;
  background:#101114;
  color:#f3f4f6;
  font-family:Arial,Helvetica,sans-serif;
">
  <main style="
    max-width:560px;
    margin:0 auto;
    padding:32px;
    background:#1b1d22;
    border:1px solid #30343c;
    border-radius:12px;
  ">
    <div style="
      font-size:12px;
      font-weight:bold;
      letter-spacing:3px;
      color:#a5a9b3;
      margin-bottom:28px;
    ">KHOSTER</div>

    <h1 style="
      margin:0 0 20px;
      font-size:25px;
      line-height:1.3;
      color:#ffffff;
    ">{safe_title}</h1>

    {content}

    <div style="
      border-top:1px solid #363943;
      margin-top:32px;
      padding-top:18px;
      color:#9ca3af;
      font-size:12px;
      line-height:1.6;
    ">
      This is an automated email from Khoster.
    </div>
  </main>
</body>
</html>"""


def html_paragraph(message: str) -> str:
    """Render a safely escaped HTML paragraph."""

    return f"""<p style="
      margin:0 0 18px;
      font-size:15px;
      line-height:1.7;
      color:#d1d5db;
      white-space:pre-wrap;
    ">{escape_html(message)}</p>"""


def html_button(label: str, url: str) -> str:
    """Render a call-to-action button."""

    safe_label = escape_html(label)
    safe_url = escape_html(url)

    return f"""<p style="margin:26px 0;">
      <a href="{safe_url}" style="
        display:inline-block;
        padding:13px 22px;
        border-radius:7px;
        background:#e5e7eb;
        color:#111827;
        font-size:14px;
        font-weight:bold;
        text-decoration:none;
      ">{safe_label}</a>
    </p>"""


# ==========================================
# NOTIFICATION EMAIL
# ==========================================

def render_notification(payload: dict) -> RenderedEmail:
    """Render a general account notification."""

    title = clean_text(
        payload.get("title"),
        180,
    ) or "Khoster notification"

    message = clean_text(
        payload.get("message"),
        5000,
    ) or "You have a new notification."

    body = html_paragraph(message)

    return RenderedEmail(
        subject=title,
        text=f"{title}\n\n{message}\n\nKhoster",
        html=html_layout(title, body),
    )


# ==========================================
# INVITATION EMAIL
# ==========================================

def render_invitation(payload: dict) -> RenderedEmail:
    """Render an invitation to join Khoster."""

    invitation_code = safe_token(
        payload.get("invitation_code")
    )

    inviter = clean_text(
        payload.get("inviter_username"),
        30,
    ) or "A Khoster administrator"

    registration_url = create_site_link(
        f"/register?invite={invitation_code}"
    )

    title = "You're invited to Khoster"

    body = (
        html_paragraph(
            f"{inviter} invited you to join Khoster."
        )
        + html_paragraph(
            "Use the invitation below to create your account."
        )
        + html_button(
            "Accept invitation",
            registration_url,
        )
        + html_paragraph(
            "Keep this invitation private. It can only be used once."
        )
    )

    text = (
        f"{title}\n\n"
        f"{inviter} invited you to join Khoster.\n\n"
        f"Register here:\n{registration_url}\n\n"
        "This invitation can only be used once."
    )

    return RenderedEmail(
        subject=title,
        text=text,
        html=html_layout(title, body),
    )


# ==========================================
# POST APPROVAL EMAIL
# ==========================================

def render_post_approved(payload: dict) -> RenderedEmail:
    """Notify a member that their post was approved."""

    post_title = clean_text(
        payload.get("post_title"),
        180,
    )

    post_slug = clean_text(
        payload.get("post_slug"),
        220,
    )

    if not re.fullmatch(r"[a-zA-Z0-9_-]+", post_slug):
        raise ValueError("Invalid published post slug.")

    post_url = create_site_link(
        f"/posts/{quote(post_slug, safe='-_')}"
    )

    title = "Your Khoster post was approved"

    body = (
        html_paragraph(
            f"Your post '{post_title}' has been approved."
        )
        + html_button(
            "View published post",
            post_url,
        )
    )

    return RenderedEmail(
        subject=title,
        text=(
            f"{title}\n\n"
            f"Your post '{post_title}' has been approved.\n\n"
            f"View it here:\n{post_url}"
        ),
        html=html_layout(title, body),
    )


# ==========================================
# POST REJECTION EMAIL
# ==========================================

def render_post_rejected(payload: dict) -> RenderedEmail:
    """Notify a member that their post was rejected."""

    post_title = clean_text(
        payload.get("post_title"),
        180,
    )

    reason = clean_text(
        payload.get("reason"),
        2000,
    ) or "No additional reason was provided."

    title = "Update about your Khoster submission"

    body = (
        html_paragraph(
            f"Your post '{post_title}' was not approved."
        )
        + html_paragraph(
            f"Administrator feedback: {reason}"
        )
    )

    return RenderedEmail(
        subject=title,
        text=(
            f"{title}\n\n"
            f"Your post '{post_title}' was not approved.\n\n"
            f"Administrator feedback:\n{reason}"
        ),
        html=html_layout(title, body),
    )


# ==========================================
# EMAIL VERIFICATION
# ==========================================

def render_email_verification(payload: dict) -> RenderedEmail:
    """Render an email-address verification message."""

    token = safe_token(
        payload.get("verification_token")
    )

    verification_url = create_site_link(
        f"/verify-email?token={token}"
    )

    title = "Verify your Khoster email address"

    body = (
        html_paragraph(
            "Please verify your email address to complete "
            "your Khoster account setup."
        )
        + html_button(
            "Verify email address",
            verification_url,
        )
        + html_paragraph(
            "If you did not create this account, you can ignore this email."
        )
    )

    return RenderedEmail(
        subject=title,
        text=(
            f"{title}\n\n"
            "Verify your email address:\n"
            f"{verification_url}\n\n"
            "If you did not create this account, ignore this email."
        ),
        html=html_layout(title, body),
    )


# ==========================================
# PASSWORD RESET
# ==========================================

def render_password_reset(payload: dict) -> RenderedEmail:
    """Render a password reset email."""

    token = safe_token(
        payload.get("reset_token")
    )

    reset_url = create_site_link(
        f"/reset-password?token={token}"
    )

    title = "Reset your Khoster password"

    body = (
        html_paragraph(
            "A password reset was requested for your Khoster account."
        )
        + html_button(
            "Reset password",
            reset_url,
        )
        + html_paragraph(
            "If you did not request this, ignore this email. "
            "Your existing password will remain unchanged."
        )
    )

    return RenderedEmail(
        subject=title,
        text=(
            f"{title}\n\n"
            f"Reset your password:\n{reset_url}\n\n"
            "If you did not request this, ignore this email."
        ),
        html=html_layout(title, body),
    )


# ==========================================
# TEMPLATE REGISTRY
# ==========================================

EMAIL_TEMPLATES = {
    "notification": render_notification,
    "invitation": render_invitation,
    "post_approved": render_post_approved,
    "post_rejected": render_post_rejected,
    "email_verification": render_email_verification,
    "password_reset": render_password_reset,
}


# ==========================================
# PUBLIC TEMPLATE RENDERER
# ==========================================

def render_email(
    template_name: str,
    payload: dict,
) -> RenderedEmail:
    """
    Render a registered Khoster email template.

    Raises ValueError for unsupported templates
    or invalid template data.
    """

    if template_name not in EMAIL_TEMPLATES:
        raise ValueError(
            f"Unsupported Khoster email template: {template_name}"
        )

    if not isinstance(payload, dict):
        raise ValueError("Email payload must be an object.")

    return EMAIL_TEMPLATES[template_name](payload)
