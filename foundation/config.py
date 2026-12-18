"""Feature predicates over settings.

These live here rather than in config/settings/base.py because Django's
Settings object copies only UPPERCASE module attributes -- a function defined
beside the values is silently dropped, and every call site then raises
AttributeError at runtime instead of failing at import.

Reading them through django.conf.settings also means a test that overrides a
setting changes the answer, which a value captured at import time would not.
"""
from __future__ import annotations

from django.conf import settings


def email_enabled() -> bool:
    """Can we link mailboxes and send at all?

    All three are required: the OAuth pair to obtain a credential, and the
    Fernet key to store one. Missing any of them must refuse cleanly rather
    than fail halfway through a consent round trip.
    """
    return bool(
        (settings.GOOGLE_CLIENT_ID or "").strip()
        and (settings.GOOGLE_CLIENT_SECRET or "").strip()
        and (settings.EMAIL_ENCRYPTION_KEY or "").strip()
    )


def n8n_enabled() -> bool:
    return bool((settings.N8N_WEBHOOK_URL or "").strip())
