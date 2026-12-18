"""Rate limits, per scope. Replaces the predecessor's slowapi decorators.

Budgets are unchanged from the FastAPI build, because they were chosen against
the same endpoints: credential-guessing surfaces are tight, the workflow hook is
loose enough for n8n's own retries.
"""
from __future__ import annotations

from rest_framework.throttling import AnonRateThrottle, ScopedRateThrottle


class IdentityThrottle(AnonRateThrottle):
    """signup / signin / refresh / revoke -- the password and token surface."""

    scope = "identity"


class HookThrottle(AnonRateThrottle):
    """n8n's workflow-result callback. Generous: n8n retries are legitimate."""

    scope = "hook"


class SweepThrottle(AnonRateThrottle):
    scope = "sweep"


class OAuthReturnThrottle(AnonRateThrottle):
    """Google's redirect target. Unauthenticated by necessity, so capped."""

    scope = "oauth_return"


__all__ = [
    "IdentityThrottle",
    "HookThrottle",
    "SweepThrottle",
    "OAuthReturnThrottle",
    "ScopedRateThrottle",
]
