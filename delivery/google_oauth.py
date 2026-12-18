"""Google OAuth: signed state, consent URL, token exchange, refresh, identity.

Nothing in this module touches the database and nothing logs a token or a code.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
# OpenID Connect, not Gmail. This reveals the signed-in address and nothing
# about the mailbox. Gmail's own users.getProfile is deliberately NOT used: it
# accepts only gmail.readonly / modify / metadata / compose / full mail access,
# and adding a mail-READ scope merely to learn an address would be a bad trade.
USERINFO_ENDPOINT = "https://openidconnect.googleapis.com/v1/userinfo"

# Send-only. `openid email` adds the address and nothing else, so a leaked
# token cannot read a single message.
SCOPES = ("openid", "email", "https://www.googleapis.com/auth/gmail.send")

# Asserted absent by a test. If any of these ever appears in the consent URL,
# the grant can read mail and the trade above has been quietly reversed.
FORBIDDEN_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.metadata",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://mail.google.com/",
)


class OAuthError(RuntimeError):
    """Google refused, or answered something unusable."""


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64url_decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


class OAuthStateCodec:
    """Bind one consent round trip to one customer, for a short window.

    Google calls the redirect endpoint with no Authorization header, so this
    signed value is the ONLY thing standing between a stray or forged callback
    and a Google account being attached to the wrong customer.
    """

    @staticmethod
    def _key() -> bytes:
        # Derived from the JWT secret through a distinct label rather than
        # shared with it, so a state value can never be replayed as a bearer
        # token and vice versa.
        base = settings.AUTH_JWT_SECRET.encode()
        return hashlib.sha256(b"email-oauth-state:" + base).digest()

    @classmethod
    def issue(cls, customer_id: str) -> str:
        expires = int(time.time()) + settings.EMAIL_OAUTH_STATE_TTL
        payload = f"{customer_id}:{secrets.token_urlsafe(16)}:{expires}"
        signature = hmac.new(cls._key(), payload.encode(), hashlib.sha256).hexdigest()
        return f"{_b64url_encode(payload.encode())}.{signature}"

    @classmethod
    def parse(cls, state: str | None) -> str:
        """Return the customer id. Never trusts the payload before the MAC."""
        if not state or "." not in state:
            raise OAuthError("Missing or malformed state")

        encoded, _, provided = state.partition(".")
        try:
            payload = _b64url_decode(encoded).decode()
        except Exception as exc:
            raise OAuthError("Malformed state") from exc

        expected = hmac.new(cls._key(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, provided):
            raise OAuthError("State signature does not verify")

        parts = payload.split(":")
        if len(parts) != 3:
            raise OAuthError("Malformed state payload")

        customer_id, _nonce, raw_expiry = parts
        try:
            expires = int(raw_expiry)
        except ValueError as exc:
            raise OAuthError("Malformed state expiry") from exc

        if expires < int(time.time()):
            raise OAuthError("State has expired - start the connection again")

        return customer_id


class GoogleOAuthClient:
    def __init__(self, timeout: int | None = None) -> None:
        self.timeout = timeout or settings.EMAIL_TIMEOUT_SECONDS

    # --- consent -------------------------------------------------------------

    def authorization_url(self, customer_id: str) -> tuple[str, int]:
        params = {
            "client_id": settings.GOOGLE_CLIENT_ID,
            "redirect_uri": settings.GOOGLE_REDIRECT_URI,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            # offline + consent together are what actually produce a refresh
            # token; without prompt=consent Google omits it on a repeat grant.
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": OAuthStateCodec.issue(str(customer_id)),
        }
        return f"{AUTH_ENDPOINT}?{urlencode(params)}", settings.EMAIL_OAUTH_STATE_TTL

    # --- tokens --------------------------------------------------------------

    @staticmethod
    def _expiry_from(expires_in) -> datetime | None:
        try:
            seconds = int(expires_in)
        except (TypeError, ValueError):
            return None
        # A minute of headroom, so a token never expires mid-send.
        return datetime.now(timezone.utc) + timedelta(seconds=max(seconds - 60, 0))

    def _post_token(self, data: dict, what: str) -> dict:
        try:
            response = httpx.post(TOKEN_ENDPOINT, data=data, timeout=self.timeout)
        except httpx.HTTPError as exc:
            raise OAuthError(f"Could not reach Google's token endpoint: {exc}") from exc
        if response.status_code != 200:
            # Google's body echoes error + error_description, never the secret.
            raise OAuthError(f"{what} failed ({response.status_code}): {response.text[:300]}")
        body = response.json()
        if not body.get("access_token"):
            raise OAuthError(f"{what} returned no access_token")
        return body

    def exchange_code(self, code: str) -> dict:
        """Swap the one-time code for tokens. Returns plaintext - seal before storing."""
        body = self._post_token(
            {
                "code": code,
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "redirect_uri": settings.GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code",
            },
            "Token exchange",
        )
        return {
            "access_token": body["access_token"],
            "refresh_token": body.get("refresh_token"),
            "expires_at": self._expiry_from(body.get("expires_in")),
            "scopes": body.get("scope") or "",
        }

    def refresh(self, refresh_token: str) -> dict:
        body = self._post_token(
            {
                "refresh_token": refresh_token,
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "grant_type": "refresh_token",
            },
            "Token refresh",
        )
        return {
            "access_token": body["access_token"],
            "expires_at": self._expiry_from(body.get("expires_in")),
            "scopes": body.get("scope") or "",
        }

    # --- identity ------------------------------------------------------------

    def sender_address(self, access_token: str) -> str:
        """Ask Google who this token belongs to.

        The address is read from the grant itself, never from anything the
        caller typed -- otherwise a customer could claim to send as someone else.
        """
        try:
            response = httpx.get(
                USERINFO_ENDPOINT,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=self.timeout,
            )
        except httpx.HTTPError as exc:
            raise OAuthError(f"Could not reach Google to identify the account: {exc}") from exc

        if response.status_code != 200:
            raise OAuthError(
                f"Account lookup failed ({response.status_code}): {response.text[:200]} - "
                "the grant may be missing the 'openid email' scopes"
            )

        body = response.json() or {}
        address = body.get("email")
        if not address:
            raise OAuthError("Google returned no email address for this grant")
        if body.get("email_verified") is False:
            raise OAuthError(f"Google reports {address} as unverified - refusing to send from it")
        return address
