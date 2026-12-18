"""One error type, one envelope, one handler.

Every failure the API produces -- ours, DRF's, Django's or an unhandled
exception -- leaves through `drf_exception_handler` and arrives at the client
shaped the same way:

    {"error": {"code": ..., "message": ..., "request_id": ..., "details": ...}}

A caller can therefore branch on `error.code` without parsing prose, and every
response carries the request id that ties it to a log line.
"""
from __future__ import annotations

import logging
import uuid

from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from rest_framework import status as http
from rest_framework.exceptions import APIException, NotAuthenticated
from rest_framework.exceptions import NotFound as DrfNotFound
from rest_framework.exceptions import Throttled, ValidationError
from rest_framework.response import Response

logger = logging.getLogger(__name__)


class AppError(Exception):
    """A failure we chose, with a machine-readable code and an HTTP status.

    Subclasses below fix the status so a call site states only what went wrong,
    never how it maps onto HTTP -- that mapping belongs in one place.
    """

    status_code = http.HTTP_500_INTERNAL_SERVER_ERROR
    default_code = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details=None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.details = details
        if status_code is not None:
            self.status_code = status_code


class BadRequest(AppError):
    status_code = http.HTTP_400_BAD_REQUEST
    default_code = "BAD_REQUEST"


class Unauthorized(AppError):
    status_code = http.HTTP_401_UNAUTHORIZED
    default_code = "UNAUTHORIZED"


class Forbidden(AppError):
    status_code = http.HTTP_403_FORBIDDEN
    default_code = "FORBIDDEN"


class NotFound(AppError):
    status_code = http.HTTP_404_NOT_FOUND
    default_code = "NOT_FOUND"


class Conflict(AppError):
    status_code = http.HTTP_409_CONFLICT
    default_code = "CONFLICT"


class Unprocessable(AppError):
    status_code = http.HTTP_422_UNPROCESSABLE_ENTITY
    default_code = "UNPROCESSABLE"


class Unavailable(AppError):
    status_code = http.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "SERVICE_UNAVAILABLE"


class UpstreamFailed(AppError):
    status_code = http.HTTP_502_BAD_GATEWAY
    default_code = "UPSTREAM_FAILED"


def envelope(code: str, message: str, request_id: str, details=None) -> dict:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id,
            "details": details,
        }
    }


def _request_id(request) -> str:
    return getattr(request, "request_id", None) or uuid.uuid4().hex


def _validation_details(detail) -> list[dict]:
    """Flatten DRF's nested error structure into [{field, message}, ...]."""
    out: list[dict] = []

    def walk(node, path: tuple[str, ...]) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, path + (str(key),))
        elif isinstance(node, list):
            for item in node:
                walk(item, path)
        else:
            out.append(
                {"field": ".".join(path) or "non_field_errors", "message": str(node)}
            )

    walk(detail, ())
    return out


def drf_exception_handler(exc, context):
    """The single exit for every error. Registered as DRF's EXCEPTION_HANDLER."""
    request = context.get("request")
    rid = _request_id(request)

    if isinstance(exc, AppError):
        logger.warning("app_error code=%s status=%s rid=%s", exc.code, exc.status_code, rid)
        return Response(
            envelope(exc.code, exc.message, rid, exc.details), status=exc.status_code
        )

    if isinstance(exc, ValidationError):
        return Response(
            envelope("VALIDATION_ERROR", "Request validation failed", rid,
                     _validation_details(exc.detail)),
            status=http.HTTP_422_UNPROCESSABLE_ENTITY,
        )

    if isinstance(exc, (Http404, DrfNotFound)):
        return Response(
            envelope("NOT_FOUND", "Not found", rid), status=http.HTTP_404_NOT_FOUND
        )

    if isinstance(exc, (NotAuthenticated,)):
        return Response(
            envelope("UNAUTHORIZED", "Authentication credentials were not provided", rid),
            status=http.HTTP_401_UNAUTHORIZED,
        )

    if isinstance(exc, PermissionDenied):
        return Response(
            envelope("FORBIDDEN", "Permission denied", rid), status=http.HTTP_403_FORBIDDEN
        )

    if isinstance(exc, Throttled):
        return Response(
            envelope("RATE_LIMITED", "Too many requests - slow down", rid,
                     {"retry_after_seconds": exc.wait}),
            status=http.HTTP_429_TOO_MANY_REQUESTS,
        )

    if isinstance(exc, APIException):
        detail = exc.detail if isinstance(exc.detail, str) else "Request error"
        return Response(
            envelope(getattr(exc, "default_code", "API_ERROR").upper(), detail, rid),
            status=exc.status_code,
        )

    # Anything left is a bug. Log the traceback; tell the caller nothing but the
    # request id, which is enough for us to find it and useless to an attacker.
    logger.exception("unhandled_exception rid=%s", rid)
    return Response(
        envelope("INTERNAL_ERROR", "An internal error occurred", rid),
        status=http.HTTP_500_INTERNAL_SERVER_ERROR,
    )


def plain_error_response(code: str, message: str, status_code: int, request_id: str):
    """The same envelope for code that runs outside DRF, i.e. middleware."""
    return JsonResponse(envelope(code, message, request_id), status=status_code)
