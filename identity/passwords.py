"""Argon2id, used directly.

Not through Django's hasher chain: we want `check_needs_rehash` and a constant
-time dummy verify, and routing those through PASSWORD_HASHERS would obscure
both. Parameters match the predecessor so existing hashes stay verifiable.
"""
from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_PASSWORD_LENGTH = 6
MAX_PASSWORD_LENGTH = 128


class Argon2Hasher:
    def __init__(self) -> None:
        self._ph = PasswordHasher(
            time_cost=3, memory_cost=65536, parallelism=1, hash_len=32, salt_len=16
        )
        # Hashed once at construction: verifying against it costs the same as a
        # real verify, which is what makes the unknown-email path indistinguishable.
        self._dummy = self._ph.hash("x" * 32)

    def validate_strength(self, password: str) -> str | None:
        if len(password) < MIN_PASSWORD_LENGTH:
            return f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
        if len(password) > MAX_PASSWORD_LENGTH:
            return f"Password must be at most {MAX_PASSWORD_LENGTH} characters"
        return None

    def hash(self, password: str) -> str:
        return self._ph.hash(password)

    def verify(self, hashed: str, password: str) -> bool:
        try:
            return self._ph.verify(hashed, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def dummy_verify(self, password: str) -> None:
        """Burn the same CPU on an unknown email as on a known one.

        Without this, "no such account" returns in microseconds and "wrong
        password" in ~50ms, and the difference enumerates the user table.
        """
        try:
            self._ph.verify(self._dummy, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            pass

    def needs_rehash(self, hashed: str) -> bool:
        try:
            return self._ph.check_needs_rehash(hashed)
        except InvalidHashError:
            return True


hasher = Argon2Hasher()
