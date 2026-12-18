"""The two endpoints n8n (or an operator) calls.

Neither is public. Both authenticate before doing any work at all.
"""
from __future__ import annotations

import json

from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from foundation.errors import BadRequest, Unauthorized
from foundation.throttles import HookThrottle, SweepThrottle
from orchestration.guards import HookAuthenticator
from orchestration.serializers import WorkflowResultSerializer
from orchestration.services.ingest import WorkflowResultIngestor
from orchestration.services.reconcile import ExecutionReconciler


class WorkflowResultHookView(APIView):
    """POST /api/v1/hooks/workflow-result

    Authentication happens against the RAW body, before parsing, for two
    reasons. An anonymous caller must not be able to probe the schema by
    reading our validation errors, and it must not be able to make us do work
    -- JSON parsing a 4 MiB body included -- on its behalf.
    """

    permission_classes = [AllowAny]
    authentication_classes: list = []
    throttle_classes = [HookThrottle]

    def post(self, request):
        raw_body = request.body
        token = request.headers.get("X-Callback-Token")
        signature = request.headers.get("X-Signature")

        if not HookAuthenticator.accepts(raw_body, token=token, signature=signature):
            raise Unauthorized(
                "Callback requires a valid X-Callback-Token or X-Signature",
                code="CALLBACK_UNAUTHENTICATED",
            )

        try:
            data = json.loads(raw_body or b"{}")
        except (ValueError, TypeError):
            raise BadRequest("Request body is not valid JSON", code="INVALID_PAYLOAD")

        # A double-encoded body parses to a str and an array to a list; either
        # would explode further in rather than here.
        if not isinstance(data, dict):
            raise BadRequest("Request body must be a JSON object", code="INVALID_PAYLOAD")

        serializer = WorkflowResultSerializer(data=data)
        if not serializer.is_valid():
            raise BadRequest(
                "Callback payload does not match the expected schema",
                code="INVALID_PAYLOAD",
            )

        validated = dict(serializer.validated_data)
        validated["run_id"] = str(validated["run_id"])
        result = WorkflowResultIngestor().ingest(validated)
        return Response(result, status=status.HTTP_200_OK)


class SweepStalledHookView(APIView):
    """POST /api/v1/hooks/sweep-stalled

    Always requires the HMAC signature, never the shared token: this one is for
    an operator or a cron job, both of which can sign a body, and it is a
    destructive operation (it fails runs) so it gets the stronger credential.

    The background reconciler does this job automatically; this endpoint exists
    for a deployment running without one, and to make the behaviour testable
    from outside.
    """

    permission_classes = [AllowAny]
    authentication_classes: list = []
    throttle_classes = [SweepThrottle]

    def post(self, request):
        if not HookAuthenticator.signature_ok(request.body, request.headers.get("X-Signature")):
            raise Unauthorized("Invalid callback signature", code="CALLBACK_UNAUTHENTICATED")
        expired = ExecutionReconciler().sweep_stale()
        return Response({"expired": expired}, status=status.HTTP_200_OK)
