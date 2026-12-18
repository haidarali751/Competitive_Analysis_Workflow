"""The DRF authentication class. Every protected route goes through this.

Identity comes from a verified signature and nothing else. A `customer_id` in a
request body, a query string or a header changes nothing, anywhere -- which is
the property the brief asks for and the reason this class is the only place a
Customer is resolved from a request.
"""
from __future__ import annotations

import logging
import uuid

from rest_framework.authentication import BaseAuthentication

from foundation.errors import Unauthorized
from identity.models import Customer
from identity.tokens import AccessTokenCodec, TokenInvalid

logger = logging.getLogger(__name__)

# One message for every rejection. A token that is expired, forged, revoked or
# simply gibberish must be indistinguishable from outside.
_INVALID = ("Invalid or expired token", "TOKEN_INVALID")


class JwtAuthentication(BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        header = request.META.get("HTTP_AUTHORIZATION", "")
        if not header:
            return None  # DRF turns this into 401 via IsAuthenticated

        parts = header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != self.keyword.lower():
            raise Unauthorized(
                "Missing or invalid authorization header", code="TOKEN_INVALID"
            )

        try:
            claims = AccessTokenCodec.validate(AccessTokenCodec.decode(parts[1].strip()))
        except TokenInvalid:
            logger.debug("token_rejected", exc_info=True)
            raise Unauthorized(_INVALID[0], code=_INVALID[1])

        try:
            customer_id = uuid.UUID(str(claims["sub"]))
        except (ValueError, TypeError, KeyError):
            raise Unauthorized(_INVALID[0], code=_INVALID[1])

        customer = Customer.objects.filter(id=customer_id).first()
        if customer is None or not customer.is_active:
            raise Unauthorized(_INVALID[0], code=_INVALID[1])

        # The version check is what makes revocation instant: a reuse-detected
        # family bumps this, and every access token minted before it dies here
        # without a blocklist to consult.
        if int(claims.get("tv", -1)) != customer.token_version:
            raise Unauthorized("Token has been revoked", code="TOKEN_REVOKED")

        request.auth_claims = claims
        return (customer, claims)

    def authenticate_header(self, request) -> str:
        return self.keyword
