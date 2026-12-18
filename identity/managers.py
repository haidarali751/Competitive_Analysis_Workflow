from __future__ import annotations

from django.db import models


class CustomerQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_active=True)

    def by_email(self, email: str):
        # Addresses are stored lowercase at creation, so this stays an index hit
        # rather than a functional-index-less LOWER() scan.
        return self.filter(email=(email or "").strip().lower())


class CustomerManager(models.Manager.from_queryset(CustomerQuerySet)):
    """Normalisation lives here so no call site can forget it."""

    def create_customer(self, *, email: str, password_hash: str, company_name: str = ""):
        return self.create(
            email=(email or "").strip().lower(),
            password_hash=password_hash,
            company_name=(company_name or "").strip(),
        )
