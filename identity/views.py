"""Identity endpoints, one class per operation."""
from __future__ import annotations

from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from foundation.throttles import IdentityThrottle
from identity.serializers import (
    ProfileSerializer,
    RefreshSerializer,
    SigninSerializer,
    SignupSerializer,
)
from identity.services.sessions import SessionService
from identity.services.signin import SigninService
from identity.services.signup import SignupService


class _IdentityView(APIView):
    """Shared plumbing: unauthenticated by default, throttled, client details."""

    permission_classes = [AllowAny]
    throttle_classes = [IdentityThrottle]

    @staticmethod
    def _client(request) -> dict:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        ip = (forwarded.split(",")[0].strip() if forwarded
              else request.META.get("REMOTE_ADDR", "") or "")
        return {"ip": ip, "user_agent": request.META.get("HTTP_USER_AGENT", "")}

    def _validated(self, serializer_class, request) -> dict:
        serializer = serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data


class SignupView(_IdentityView):
    """POST /api/v1/identity/signup"""

    def post(self, request):
        data = self._validated(SignupSerializer, request)
        tokens = SignupService().register(
            email=data["email"],
            password=data["password"],
            company_name=data.get("company_name", ""),
            **self._client(request),
        )
        return Response(tokens, status=status.HTTP_201_CREATED)


class SigninView(_IdentityView):
    """POST /api/v1/identity/signin"""

    def post(self, request):
        data = self._validated(SigninSerializer, request)
        tokens = SigninService().authenticate(
            email=data["email"], password=data["password"], **self._client(request)
        )
        return Response(tokens, status=status.HTTP_200_OK)


class SessionRefreshView(_IdentityView):
    """POST /api/v1/identity/session/refresh"""

    def post(self, request):
        data = self._validated(RefreshSerializer, request)
        tokens = SessionService().rotate(data["refresh_token"], **self._client(request))
        return Response(tokens, status=status.HTTP_200_OK)


class SessionRevokeView(_IdentityView):
    """POST /api/v1/identity/session/revoke

    Always 200. Reporting whether the token existed would let a caller test
    stolen values for validity.
    """

    def post(self, request):
        data = self._validated(RefreshSerializer, request)
        SessionService().revoke(data["refresh_token"])
        return Response({"status": "ok"}, status=status.HTTP_200_OK)


class ProfileView(APIView):
    """GET /api/v1/identity/profile"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        payload = SigninService.profile(request.user)
        return Response(ProfileSerializer(payload).data, status=status.HTTP_200_OK)
