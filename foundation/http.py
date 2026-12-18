"""Middleware, as classes. Order matters and is fixed in settings.

RequestId runs outermost so every log line and every error envelope beneath it
can quote the same id; BodySizeCap runs before anything reads the body.
"""
from __future__ import annotations

import logging
import uuid

from foundation.errors import plain_error_response

logger = logging.getLogger(__name__)


class RequestIdMiddleware:
    """Tag every request, echo it on the way out.

    An error envelope quotes this id, so a user can paste one line from a failed
    response and we can find the exact request in the log.
    """

    HEADER = "X-Request-ID"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.request_id = uuid.uuid4().hex
        response = self.get_response(request)
        response[self.HEADER] = request.request_id
        return response


class BodySizeCapMiddleware:
    """Refuse an oversized body before anyone allocates it.

    4 MiB: a real dossier's JSON is far smaller, but model output length is not
    predictable and a 413 that fires on a legitimate report would be
    indistinguishable from a workflow bug.
    """

    MAX_BODY_BYTES = 4 * 1024 * 1024

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        declared = request.META.get("CONTENT_LENGTH")
        if declared:
            try:
                if int(declared) > self.MAX_BODY_BYTES:
                    return plain_error_response(
                        "PAYLOAD_TOO_LARGE",
                        "Request body too large",
                        413,
                        getattr(request, "request_id", "-"),
                    )
            except (TypeError, ValueError):
                pass
        return self.get_response(request)


class SecurityHeadersMiddleware:
    """Headers we want on every response, plus a CSP for the HTML we do serve.

    This API serves no browser UI, so there is no page here that holds a token
    and no policy needed to protect one. The only HTML it emits is machine-made:
    a rendered report, and the short confirmation page at the end of the OAuth
    round trip. Both get DOC_CSP.
    """

    # Report pages are standalone HTML built from model output. Every value is
    # escaped on the way in, and this says so a second time: no script at all.
    DOC_CSP = (
        "default-src 'none'; "
        "style-src 'unsafe-inline'; "
        "img-src data:; "
        "frame-ancestors 'none'; "
        "base-uri 'none'; "
        "object-src 'none'"
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        path = request.path

        response.setdefault("X-Content-Type-Options", "nosniff")
        response.setdefault("Referrer-Policy", "no-referrer")
        response.setdefault("X-Frame-Options", "DENY")

        if path.endswith("dossier.html") or path.endswith("/callback") or "oauth" in path:
            response.setdefault("Content-Security-Policy", self.DOC_CSP)

        # Tokens must never sit in a shared cache or a back-button page.
        if "/identity/" in path or "/mailboxes/" in path:
            response.setdefault("Cache-Control", "no-store")
            response.setdefault("Pragma", "no-cache")

        return response
