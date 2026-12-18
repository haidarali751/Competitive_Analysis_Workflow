"""Access-token codec and refresh-token factory.

Access tokens are HS256 JWTs, then gzipped and base64url-encoded. The wrapper
is not security -- it is transport: the claim set is verbose and a compressed
bearer header stays comfortably under proxy header limits. Decoding reverses it
before a single signature check, so a malformed wrapper can never reach the
verifier.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import secrets
import time
import uuid

from django.conf import settings
from joserfc import jwt
from joserfc.jwk import OctKey

MAX_BEARER_BYTES = 4096
CLOCK_LEEWAY_SECONDS = 60

REQUIRED_CLAIMS = ("iss", "aud", "sub", "iat", "nbf", "exp", "jti", "typ", "tv", "sid")


class TokenInvalid(ValueError):
    """Raised for anything wrong with a presented token. Never says what."""


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64url_decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


class AccessTokenCodec:
    """Mint and verify the short-lived bearer token."""

    @staticmethod
    def _key() -> OctKey:
        return OctKey.import_key(settings.AUTH_JWT_SECRET.encode())

    @classmethod
    def claims_for(cls, *, customer_id: str, token_version: int, family_id: str) -> dict:
        now = int(time.time())
        return {
            "iss": settings.TOKEN_ISSUER,
            "aud": settings.TOKEN_AUDIENCE,
            "sub": str(customer_id),
            "iat": now,
            "nbf": now,
            "exp": now + settings.AUTH_ACCESS_TOKEN_TTL,
            "jti": uuid.uuid4().hex,
            "typ": "access",
            "tv": int(token_version),   # cross-checked against the customer row
            "sid": str(family_id),      # which rotation chain minted this
        }

    @classmethod
    def encode(cls, claims: dict) -> str:
        header = {"alg": settings.AUTH_JWT_ALGORITHM, "typ": "JWT"}
        raw = jwt.encode(header, claims, cls._key(), algorithms=[settings.AUTH_JWT_ALGORITHM])
        return _b64url_encode(gzip.compress(raw.encode(), compresslevel=9))

    @classmethod
    def decode(cls, token: str) -> dict:
        if not token or len(token.encode()) > MAX_BEARER_BYTES:
            raise TokenInvalid("Bearer token missing or too large")
        try:
            raw = gzip.decompress(_b64url_decode(token)).decode()
        except Exception as exc:
            raise TokenInvalid("Malformed bearer token") from exc
        try:
            decoded = jwt.decode(
                raw, cls._key(), algorithms=[settings.AUTH_JWT_ALGORITHM]
            )
        except Exception as exc:
            raise TokenInvalid("Signature does not verify") from exc
        return decoded.claims

    @staticmethod
    def validate(claims: dict) -> dict:
        """Check every claim we mint. A missing one is a forgery attempt."""
        now = int(time.time())

        for field in REQUIRED_CLAIMS:
            if field not in claims:
                raise TokenInvalid(f"Missing claim: {field}")

        if claims["iss"] != settings.TOKEN_ISSUER:
            raise TokenInvalid("Invalid issuer")
        if claims["aud"] != settings.TOKEN_AUDIENCE:
            raise TokenInvalid("Invalid audience")
        # Refusing a refresh token presented as a bearer is the whole point of `typ`.
        if claims["typ"] != "access":
            raise TokenInvalid("Invalid token type")
        if int(claims["exp"]) < now - CLOCK_LEEWAY_SECONDS:
            raise TokenInvalid("Token expired")
        if int(claims["nbf"]) > now + CLOCK_LEEWAY_SECONDS:
            raise TokenInvalid("Token not yet valid")
        if int(claims["iat"]) > now + CLOCK_LEEWAY_SECONDS:
            raise TokenInvalid("Token issued in the future")

        return claims


class SessionTokenFactory:
    """Opaque refresh tokens: random bytes, stored as a hash.

    Not a JWT. A refresh token must be revocable, and a self-contained token
    cannot be revoked without the server-side list a JWT was meant to avoid.
    """

    @staticmethod
    def mint() -> str:
        return _b64url_encode(gzip.compress(secrets.token_urlsafe(32).encode(), compresslevel=9))

    @staticmethod
    def fingerprint(token: str) -> str:
        """SHA-256, not Argon2: the input is already 256 bits of entropy, so
        there is nothing to brute-force and no reason to pay a KDF per refresh."""
        return hashlib.sha256(token.encode()).hexdigest()
