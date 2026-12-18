"""Customers and their refresh-token families.

A SessionToken is one link in a rotation chain. Chains are grouped by
`family_id`: presenting a token that has already been used means either a
replay or a stolen token, and the only safe response is to revoke the whole
family -- so the family, not the individual token, is the unit of trust.
"""
from __future__ import annotations

import uuid

from django.db import models
from django.utils import timezone

from identity.managers import CustomerManager


class Customer(models.Model):
    """The authenticated principal. Everything else hangs off this row.

    Not Django's AbstractUser: there is no admin, no username, no groups and no
    permissions framework here, and inheriting them would add four tables and a
    password hasher we deliberately bypass for Argon2id.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(max_length=320, unique=True, db_index=True)
    password_hash = models.CharField(max_length=255)
    company_name = models.CharField(max_length=255, blank=True, default="")

    is_active = models.BooleanField(default=True)
    # Bumped on refresh-token reuse. Every issued access token carries the
    # version it was minted under, so one increment invalidates all of them
    # without a blocklist to store or sweep.
    token_version = models.IntegerField(default=1)

    failed_signin_count = models.IntegerField(default=0)
    last_failed_signin_at = models.DateTimeField(null=True, blank=True)
    locked_until = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = CustomerManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        db_table = "identity_customer"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.email

    # DRF checks these on request.user.
    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    def is_locked(self, *, now=None) -> bool:
        now = now or timezone.now()
        return bool(self.locked_until and self.locked_until > now)


class SessionToken(models.Model):
    """One refresh token, stored only as a SHA-256 hash.

    The raw value exists exactly twice: in the response that issued it, and in
    the request that spends it. A database dump yields hashes, which cannot be
    presented to anything.
    """

    class RevokedReason(models.TextChoices):
        LOGOUT = "logout", "Signed out"
        REUSE = "reuse_detected", "Reuse detected"
        EXPIRED = "expired", "Expired"
        ROTATED = "rotated", "Rotated"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name="session_tokens"
    )
    token_hash = models.CharField(max_length=64, unique=True)

    family_id = models.UUIDField(default=uuid.uuid4, db_index=True)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children"
    )

    issued_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    # The chain has its own deadline, so endless rotation cannot outlive the
    # original sign-in.
    family_expires_at = models.DateTimeField()

    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(
        max_length=32, choices=RevokedReason.choices, blank=True, default=""
    )

    created_ip = models.CharField(max_length=45, blank=True, default="")
    created_user_agent = models.TextField(blank=True, default="")

    class Meta:
        db_table = "identity_session_token"
        ordering = ["-issued_at"]
        indexes = [
            models.Index(fields=["customer", "revoked_at"], name="ix_session_customer_live"),
            models.Index(fields=["family_id"], name="ix_session_family"),
        ]

    def __str__(self) -> str:
        return f"session {self.id} (family {self.family_id})"

    @property
    def is_spent(self) -> bool:
        return self.used_at is not None or self.revoked_at is not None
