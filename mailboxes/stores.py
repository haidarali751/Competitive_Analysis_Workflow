from __future__ import annotations

from datetime import datetime

from foundation.stores import BaseStore
from mailboxes.models import Mailbox


class MailboxStore(BaseStore[Mailbox]):
    model = Mailbox

    def active_for(self, customer) -> Mailbox | None:
        """The caller's own connected mailbox, most recently touched first."""
        return Mailbox.objects.owned_by(customer).active().order_by("-updated_at").first()

    def for_customer_and_sender(self, customer_id, sender_email: str) -> Mailbox | None:
        return (
            Mailbox.objects.owned_by(customer_id)
            .filter(sender_email=sender_email)
            .first()
        )

    def link(
        self,
        *,
        customer,
        provider: str,
        sender_email: str,
        access_token_sealed: str,
        refresh_token_sealed: str,
        token_expires_at: datetime | None,
        scopes: str,
    ) -> Mailbox:
        existing = self.for_customer_and_sender(
            getattr(customer, "id", customer), sender_email
        )
        if existing is not None:
            existing.provider = provider
            existing.access_token_sealed = access_token_sealed
            # Google omits refresh_token on a re-consent it considers
            # redundant. Keeping the stored one beats overwriting it with "".
            if refresh_token_sealed:
                existing.refresh_token_sealed = refresh_token_sealed
            existing.token_expires_at = token_expires_at
            existing.scopes = scopes
            existing.is_active = True
            existing.last_error = ""
            return self.save(existing, fields=[
                "provider", "access_token_sealed", "refresh_token_sealed",
                "token_expires_at", "scopes", "is_active", "last_error", "updated_at",
            ])

        return self.create(
            customer=customer,
            provider=provider,
            sender_email=sender_email,
            access_token_sealed=access_token_sealed,
            refresh_token_sealed=refresh_token_sealed,
            token_expires_at=token_expires_at,
            scopes=scopes,
            is_active=True,
        )

    def refresh_access_token(
        self, mailbox: Mailbox, *, access_token_sealed: str, token_expires_at
    ) -> Mailbox:
        mailbox.access_token_sealed = access_token_sealed
        mailbox.token_expires_at = token_expires_at
        return self.save(
            mailbox, fields=["access_token_sealed", "token_expires_at", "updated_at"]
        )

    def note_error(self, mailbox: Mailbox, error: str | None) -> Mailbox:
        mailbox.last_error = (error or "")[:2000]
        return self.save(mailbox, fields=["last_error", "updated_at"])

    def unlink_all(self, customer) -> int:
        return Mailbox.objects.owned_by(customer).active().update(is_active=False)
