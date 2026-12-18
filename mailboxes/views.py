"""Mailbox endpoints.

Three require a bearer token. The OAuth return cannot: Google redirects a
browser to it with no Authorization header, so identity comes from the signed
`state` and nothing else.
"""
from __future__ import annotations

import html as html_mod

from django.http import HttpResponse
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from foundation.errors import BadRequest
from foundation.throttles import OAuthReturnThrottle
from mailboxes.serializers import (
    AuthorizeSerializer,
    MailboxStatusSerializer,
    MessageSerializer,
)
from mailboxes.services.linking import MailboxLinkingService


class MailboxAuthorizeView(APIView):
    """GET /api/v1/mailboxes/authorize"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        payload = MailboxLinkingService().authorize_url(request.user)
        return Response(AuthorizeSerializer(payload).data, status=status.HTTP_200_OK)


class MailboxOAuthReturnView(APIView):
    """Google's redirect target.

    Mounted at BOTH /api/v1/mailboxes/oauth/return and the legacy
    /api/email/callback. The legacy path is the URI registered on the live
    Google OAuth client, so keeping it means consent works with no change in
    the Google Cloud Console. See README for how to retire it.
    """

    permission_classes = [AllowAny]
    authentication_classes: list = []
    throttle_classes = [OAuthReturnThrottle]

    def get(self, request):
        error = request.query_params.get("error")
        if error:
            # The customer pressed Cancel, or Google refused the grant.
            return HttpResponse(
                self._page("Connection cancelled", f"Google reported: {error}"),
                status=400,
                content_type="text/html; charset=utf-8",
            )

        code = request.query_params.get("code")
        if not code:
            raise BadRequest(
                "Google did not return an authorization code", code="OAUTH_CODE_MISSING"
            )

        mailbox = MailboxLinkingService().complete(
            code=code, state=request.query_params.get("state")
        )
        return HttpResponse(
            self._page(
                "Email account connected",
                f"Reports will be sent from {mailbox.sender_email}. You can close this tab.",
            ),
            content_type="text/html; charset=utf-8",
        )

    @staticmethod
    def _page(title: str, detail: str) -> str:
        """A minimal page for the browser that followed Google's redirect.

        Both values are produced here or read from the Google grant, never from
        free-form request input -- and both are escaped regardless.
        """
        return (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<title>{html_mod.escape(title)}</title></head>"
            "<body style=\"font-family:system-ui,sans-serif;max-width:32rem;margin:4rem auto\">"
            f"<h1 style='font-size:1.25rem'>{html_mod.escape(title)}</h1>"
            f"<p style='color:#444'>{html_mod.escape(detail)}</p>"
            "</body></html>"
        )


class MailboxCurrentView(APIView):
    """GET and DELETE /api/v1/mailboxes/current"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        payload = MailboxLinkingService().status(request.user)
        return Response(MailboxStatusSerializer(payload).data, status=status.HTTP_200_OK)

    def delete(self, request):
        count = MailboxLinkingService().unlink(request.user)
        message = (
            "Email account disconnected" if count else "No email account was connected"
        )
        return Response(
            MessageSerializer({"message": message}).data, status=status.HTTP_200_OK
        )
