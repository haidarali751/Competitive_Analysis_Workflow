"""SecretsBox: the only code that sees a customer credential in plaintext.

Fernet (AES-128-CBC + HMAC-SHA256) over the customer's OAuth tokens. A database
dump on its own must not hand anyone a mailbox, so the ciphertext and the key
never live in the same place: the key is an environment value, the ciphertext a
column.

Nothing here logs, and callers must not log what they pass in or get back.
"""
from __future__ import annotations

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

from foundation.errors import AppError


class EncryptionUnavailable(AppError):
    default_code = "ENCRYPTION_UNAVAILABLE"
    status_code = 503


class DecryptionFailed(AppError):
    default_code = "CREDENTIAL_UNREADABLE"
    status_code = 500


@lru_cache(maxsize=1)
def _cipher() -> Fernet:
    key = (getattr(settings, "EMAIL_ENCRYPTION_KEY", "") or "").strip()
    if not key:
        raise EncryptionUnavailable(
            "EMAIL_ENCRYPTION_KEY is not set - refusing to store a credential in plaintext"
        )
    return Fernet(key.encode())


class SecretsBox:
    """Instance methods over a process-wide cached cipher."""

    @staticmethod
    def available() -> bool:
        try:
            _cipher()
        except Exception:
            return False
        return True

    @staticmethod
    def seal(plaintext: str) -> str:
        if plaintext is None:
            raise ValueError("Cannot encrypt None")
        return _cipher().encrypt(plaintext.encode()).decode()

    @staticmethod
    def open(ciphertext: str) -> str:
        if not ciphertext:
            raise DecryptionFailed("No ciphertext to decrypt")
        try:
            return _cipher().decrypt(ciphertext.encode()).decode()
        except InvalidToken as exc:
            # Deliberately says nothing about the value itself.
            raise DecryptionFailed(
                "Stored credential could not be decrypted - "
                "EMAIL_ENCRYPTION_KEY may have changed"
            ) from exc

    @staticmethod
    def reset_cache() -> None:
        """Tests change settings between cases."""
        _cipher.cache_clear()
