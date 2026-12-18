"""A customer's own sending account.

Tokens are stored as ciphertext and never as plaintext, and the row is always
reached through customer_id -- so the sender for a report can only ever be the
account belonging to the authenticated caller.
"""
from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models

from mailboxes.managers import MailboxManager


class Mailbox(models.Model):
    class Provider(models.TextChoices):
        GMAIL = "gmail_oauth", "Gmail (OAuth)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="mailboxes",
        db_index=True,
    )

    provider = models.CharField(
        max_length=30, choices=Provider.choices, default=Provider.GMAIL
    )
    # Read from the OAuth grant via OIDC userinfo, never from user input.
    sender_email = models.EmailField(max_length=320)

    # Ciphertext only. foundation.secrets_box is the only thing that reads these.
    access_token_sealed = models.TextField()
    refresh_token_sealed = models.TextField(blank=True, default="")
    token_expires_at = models.DateTimeField(null=True, blank=True)
    scopes = models.CharField(max_length=500, blank=True, default="")

    is_active = models.BooleanField(default=True)
    last_error = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = MailboxManager()

    class Meta:
        db_table = "mailbox_connection"
        ordering = ["-updated_at"]
        constraints = [
            # Reconnecting the same mailbox updates the row rather than piling
            # up copies, and two customers may each connect the same address.
            models.UniqueConstraint(
                fields=["customer", "sender_email"], name="uq_mailbox_customer_sender"
            )
        ]

    def __str__(self) -> str:
        return f"{self.sender_email} ({self.provider})"
