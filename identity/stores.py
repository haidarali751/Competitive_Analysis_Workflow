from __future__ import annotations

from datetime import datetime

from django.db import models
from django.utils import timezone

from foundation.stores import BaseStore
from identity.models import Customer, SessionToken


class CustomerStore(BaseStore[Customer]):
    model = Customer

    def by_email(self, email: str) -> Customer | None:
        return Customer.objects.by_email(email).first()

    def by_id(self, customer_id) -> Customer | None:
        return self.get(id=customer_id)

    def email_taken(self, email: str) -> bool:
        return Customer.objects.by_email(email).exists()

    def register(self, *, email: str, password_hash: str, company_name: str = "") -> Customer:
        return Customer.objects.create_customer(
            email=email, password_hash=password_hash, company_name=company_name
        )

    def note_failed_signin(self, customer: Customer) -> Customer:
        customer.failed_signin_count += 1
        customer.last_failed_signin_at = timezone.now()
        return self.save(customer, fields=["failed_signin_count", "last_failed_signin_at"])

    def lock_until(self, customer: Customer, until: datetime) -> Customer:
        customer.locked_until = until
        return self.save(customer, fields=["locked_until"])

    def clear_signin_failures(self, customer: Customer) -> Customer:
        customer.failed_signin_count = 0
        customer.last_failed_signin_at = None
        customer.locked_until = None
        return self.save(
            customer, fields=["failed_signin_count", "last_failed_signin_at", "locked_until"]
        )

    def set_password_hash(self, customer: Customer, password_hash: str) -> Customer:
        customer.password_hash = password_hash
        return self.save(customer, fields=["password_hash", "updated_at"])

    def bump_token_version(self, customer: Customer) -> int:
        """Invalidate every outstanding access token for this customer at once."""
        Customer.objects.filter(pk=customer.pk).update(
            token_version=models.F("token_version") + 1
        )
        customer.refresh_from_db(fields=["token_version"])
        return customer.token_version


class SessionTokenStore(BaseStore[SessionToken]):
    model = SessionToken

    def by_fingerprint(self, token_hash: str) -> SessionToken | None:
        return (
            SessionToken.objects.select_related("customer")
            .filter(token_hash=token_hash)
            .first()
        )

    def issue(
        self,
        *,
        customer: Customer,
        token_hash: str,
        family_id,
        expires_at: datetime,
        family_expires_at: datetime,
        parent: SessionToken | None = None,
        ip: str = "",
        user_agent: str = "",
    ) -> SessionToken:
        return self.create(
            customer=customer,
            token_hash=token_hash,
            family_id=family_id,
            parent=parent,
            expires_at=expires_at,
            family_expires_at=family_expires_at,
            created_ip=(ip or "")[:45],
            created_user_agent=(user_agent or "")[:1000],
        )

    def mark_used(self, token: SessionToken) -> SessionToken:
        token.used_at = timezone.now()
        return self.save(token, fields=["used_at"])

    def revoke(self, token: SessionToken, reason: str) -> SessionToken:
        token.revoked_at = timezone.now()
        token.revoked_reason = reason
        return self.save(token, fields=["revoked_at", "revoked_reason"])

    def revoke_family(self, family_id, reason: str) -> int:
        """One UPDATE, not a loop: reuse detection must close every door at once."""
        return SessionToken.objects.filter(
            family_id=family_id, revoked_at__isnull=True
        ).update(revoked_at=timezone.now(), revoked_reason=reason)
