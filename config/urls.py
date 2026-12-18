"""The whole API surface, in one readable table.

Everything lives under /api/v1/ except two deliberate exceptions, both
documented where they are mounted.
"""
from __future__ import annotations

from django.http import JsonResponse
from django.urls import include, path
from django.views import View

from mailboxes.views import MailboxOAuthReturnView


class HealthzView(View):
    """GET /healthz - liveness only. No auth, no database query."""

    def get(self, request):
        return JsonResponse({"status": "ok", "service": "competitive-analysis"})


def _root(request):
    """GET / - a pointer, because there is nothing to serve here.

    This API has no browser UI and no schema endpoint, so the one URL a person
    is most likely to try would otherwise be a bare 404. It answers for itself
    instead: where health lives, where the API lives, and where the docs are.
    """
    return JsonResponse({
        "service": "competitive-analysis",
        "status": "ok",
        "detail": "This is a JSON API. There is no browser UI.",
        "health": "/healthz",
        "api_root": "/api/v1/",
        "documentation": ["README.md", "docs/api-walkthrough.md"],
    })


urlpatterns = [
    path("healthz", HealthzView.as_view(), name="healthz"),

    path("api/v1/identity/", include("identity.urls")),
    path("api/v1/", include("comparisons.urls")),
    path("api/v1/mailboxes/", include("mailboxes.urls")),
    path("api/v1/hooks/", include("orchestration.urls")),

    # --- deliberate exception to the /api/v1 rule ---------------------------
    # This exact URI is registered as an authorised redirect on the live Google
    # OAuth client. Mounting the same view here means consent keeps working
    # with no change in the Google Cloud Console, while new integrations use
    # /api/v1/mailboxes/oauth/return. To retire it: add the versioned URI in
    # the console, point GOOGLE_REDIRECT_URI at it, delete this line.
    path("api/email/callback", MailboxOAuthReturnView.as_view(), name="oauth-return-legacy"),

    path("", _root, name="root"),
]
