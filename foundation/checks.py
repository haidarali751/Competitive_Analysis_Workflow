"""Boot-time configuration checks.

The predecessor validated config with Pydantic and exited on a bad value. Django
has no equivalent, so these are registered with the system-check framework: a
placeholder JWT secret or an unparseable Fernet key stops `runserver`,
`migrate` and `gunicorn` at startup, rather than surfacing hours later as a
mysterious 500 on the first send.
"""
from __future__ import annotations

from django.conf import settings
from django.core.checks import Error, Warning, register

PLACEHOLDERS = {"", "changeme", "secret", "test", "placeholder", "xxx", "none"}


@register()
def check_jwt_secret(app_configs, **kwargs):
    issues = []
    raw = (getattr(settings, "AUTH_JWT_SECRET", "") or "").strip()
    if raw.lower() in PLACEHOLDERS:
        issues.append(Error("AUTH_JWT_SECRET is unset or a placeholder value.",
                            hint='python -c "import secrets; print(secrets.token_urlsafe(32))"',
                            id="foundation.E001"))
    elif len(raw) < 32:
        issues.append(Error(f"AUTH_JWT_SECRET must be at least 32 characters (got {len(raw)}).",
                            id="foundation.E002"))
    return issues


@register()
def check_encryption_key(app_configs, **kwargs):
    issues = []
    raw = (getattr(settings, "EMAIL_ENCRYPTION_KEY", "") or "").strip()
    if not raw:
        issues.append(Warning(
            "EMAIL_ENCRYPTION_KEY is unset - mailbox linking and report delivery "
            "will refuse to run. Everything else works.",
            hint='python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"',
            id="foundation.W001"))
        return issues
    try:
        from cryptography.fernet import Fernet

        Fernet(raw.encode())
    except Exception:
        issues.append(Error(
            "EMAIL_ENCRYPTION_KEY is not a valid Fernet key. Every stored customer "
            "token would be unreadable, so this fails the boot rather than the first send.",
            id="foundation.E003"))
    return issues


@register()
def check_callback_credentials(app_configs, **kwargs):
    """The hook fails closed, so an unset token is a stalled pipeline, not a hole."""
    issues = []
    if not (getattr(settings, "N8N_CALLBACK_TOKEN", "") or "").strip():
        issues.append(Warning(
            "N8N_CALLBACK_TOKEN is unset. The workflow-result hook fails closed, so "
            "every run will sit in `running` until the reconciler fails it.",
            id="foundation.W002"))
    if not (getattr(settings, "N8N_CALLBACK_SECRET", "") or "").strip():
        issues.append(Warning(
            "N8N_CALLBACK_SECRET is unset. The HMAC path and /hooks/sweep-stalled "
            "are unavailable; the token path still works.",
            id="foundation.W003"))
    return issues


@register()
def check_google_oauth(app_configs, **kwargs):
    issues = []
    cid = (getattr(settings, "GOOGLE_CLIENT_ID", "") or "").strip()
    csec = (getattr(settings, "GOOGLE_CLIENT_SECRET", "") or "").strip()
    if bool(cid) != bool(csec):
        issues.append(Error(
            "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET must be set together.",
            id="foundation.E004"))
    return issues
