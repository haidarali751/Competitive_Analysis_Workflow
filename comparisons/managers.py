from __future__ import annotations

from django.db import models


class ComparisonQuerySet(models.QuerySet):
    def owned_by(self, customer):
        """THE isolation boundary.

        Every customer-facing read of a comparison goes through this method, so
        "no customer can reach another's data" is verifiable by finding its
        callers rather than by auditing every query in the project. A foreign id
        yields an empty queryset, which the service turns into 404 -- not 403,
        because 403 would confirm the row exists.
        """
        customer_id = getattr(customer, "id", customer)
        return self.filter(customer_id=customer_id)

    def with_dossier(self):
        return self.select_related("dossier")

    def running(self):
        return self.filter(status="running")

    def newest_first(self):
        return self.order_by("-created_at")


class ComparisonManager(models.Manager.from_queryset(ComparisonQuerySet)):
    pass
