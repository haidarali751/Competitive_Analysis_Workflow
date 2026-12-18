"""Issuing and rotating refresh-token families."""
from __future__ import annotations

import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from foundation.errors import Unauthorized
from foundation.services import BaseService
from identity.models import Customer, SessionToken
from identity.stores import CustomerStore, SessionTokenStore
from identity.tokens import AccessTokenCodec, SessionTokenFactory


class SessionService(BaseService):
    def __init__(
        self,
        customers: CustomerStore | None = None,
        sessions: SessionTokenStore | None = None,
    ) -> None:
        super().__init__()
        self.customers = customers or CustomerStore()
        self.sessions = sessions or SessionTokenStore()

    # --- issuing -------------------------------------------------------------

    def issue_pair(
        self,
        customer: Customer,
        *,
        ip: str = "",
        user_agent: str = "",
        family_id=None,
        family_expires_at=None,
        parent: SessionToken | None = None,
    ) -> dict:
        now = timezone.now()
        family_id = family_id or uuid.uuid4()
        family_expires_at = family_expires_at or (
            now + timedelta(seconds=settings.AUTH_REFRESH_TOKEN_TTL)
        )

        raw_refresh = SessionTokenFactory.mint()
        self.sessions.issue(
            customer=customer,
            token_hash=SessionTokenFactory.fingerprint(raw_refresh),
            family_id=family_id,
            expires_at=now + timedelta(seconds=settings.AUTH_REFRESH_TOKEN_TTL),
            family_expires_at=family_expires_at,
            parent=parent,
            ip=ip,
            user_agent=user_agent,
        )

        access = AccessTokenCodec.encode(
            AccessTokenCodec.claims_for(
                customer_id=str(customer.id),
                token_version=customer.token_version,
                family_id=str(family_id),
            )
        )
        return {
            "access_token": access,
            "refresh_token": raw_refresh,
            "token_type": "bearer",
            "expires_in": settings.AUTH_ACCESS_TOKEN_TTL,
        }

    # --- rotating ------------------------------------------------------------

    def rotate(self, raw_token: str, *, ip: str = "", user_agent: str = "") -> dict:
        """Spend one refresh token, return a fresh pair.

        NOT wrapped in a single atomic block, and that is the point. Reuse
        detection and expiry both WRITE and then RAISE; if those writes shared
        one transaction with the raise, Django would roll them back and the
        revocation would never reach the database -- reuse detection would log
        a warning, return 401, and leave the stolen family fully usable.

        Each writing branch therefore commits in its own block and raises after
        it closes.

        The order below is deliberate too: reuse is checked before expiry,
        because a replayed token that has also expired is still a replay and
        must still burn the family.
        """
        token = self.sessions.by_fingerprint(SessionTokenFactory.fingerprint(raw_token))
        if token is None:
            raise Unauthorized("Invalid refresh token", code="SESSION_TOKEN_INVALID")

        if token.is_spent:
            # Either a replay or a stolen token being raced against the real
            # client. We cannot tell which, so we assume the worse one: kill the
            # family and every access token minted under this customer.
            with transaction.atomic():
                self.sessions.revoke_family(
                    token.family_id, SessionToken.RevokedReason.REUSE
                )
                self.customers.bump_token_version(token.customer)
            self.log.warning(
                "refresh_reuse_detected family=%s customer=%s",
                token.family_id, token.customer_id,
            )
            raise Unauthorized(
                "Refresh token reuse detected - all sessions revoked",
                code="SESSION_REUSE_DETECTED",
            )

        now = timezone.now()
        if token.expires_at < now or token.family_expires_at < now:
            with transaction.atomic():
                self.sessions.revoke(token, SessionToken.RevokedReason.EXPIRED)
            raise Unauthorized("Refresh token expired", code="SESSION_TOKEN_EXPIRED")

        customer = token.customer
        if not customer.is_active:
            raise Unauthorized("Invalid refresh token", code="SESSION_TOKEN_INVALID")

        # The happy path IS atomic: marking the old token spent and issuing its
        # replacement must both happen or neither, or a crash between them
        # would leave the family with no live token at all.
        with transaction.atomic():
            self.sessions.mark_used(token)
            return self.issue_pair(
                customer,
                ip=ip,
                user_agent=user_agent,
                family_id=token.family_id,
                family_expires_at=token.family_expires_at,
                parent=token,
            )

    # --- revoking ------------------------------------------------------------

    def revoke(self, raw_token: str) -> int:
        """Sign out. Unknown tokens report success: an attacker must not learn
        whether a value they hold was ever real."""
        token = self.sessions.by_fingerprint(SessionTokenFactory.fingerprint(raw_token))
        if token is None:
            return 0
        return self.sessions.revoke_family(token.family_id, SessionToken.RevokedReason.LOGOUT)
