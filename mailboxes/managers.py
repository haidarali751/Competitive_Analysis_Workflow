from __future__ import annotations

from django.db import models


class MailboxQuerySet(models.QuerySet):
    def owned_by(self, customer):
        """Every mailbox read is scoped to one customer. No exceptions.

        This is the isolation boundary for the highest-weighted requirement:
        customer A must not be able to cause the system to send as customer B.
        """
        customer_id = getattr(customer, "id", customer)
        return self.filter(customer_id=customer_id)

    def active(self):
        return self.filter(is_active=True)


class MailboxManager(models.Manager.from_queryset(MailboxQuerySet)):
    pass
