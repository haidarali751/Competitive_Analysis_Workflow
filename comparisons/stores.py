from __future__ import annotations

from datetime import datetime

from django.utils import timezone

from comparisons.enums import DeliveryStatus, RunStatus
from comparisons.models import Comparison, Dossier
from foundation.stores import BaseStore


class ComparisonStore(BaseStore[Comparison]):
    model = Comparison

    # --- scoped reads: the customer-facing path -----------------------------

    def for_customer(self, customer, comparison_id) -> Comparison | None:
        """The only way a request handler may fetch a comparison."""
        return (
            Comparison.objects.owned_by(customer)
            .with_dossier()
            .filter(id=comparison_id)
            .first()
        )

    def list_for_customer(self, customer) -> list[Comparison]:
        return list(
            Comparison.objects.owned_by(customer).with_dossier().newest_first()
        )

    # --- unscoped reads: internal paths only --------------------------------

    def by_id(self, comparison_id) -> Comparison | None:
        """No customer filter. Legitimate for exactly two callers: the n8n
        callback (which is authenticated by shared secret and knows only a run
        id) and the reconciler (which runs as the system). Both resolve
        ownership from this row rather than from anything they were told."""
        return Comparison.objects.with_dossier().filter(id=comparison_id).first()

    def locked_by_id(self, comparison_id) -> Comparison | None:
        """SELECT ... FOR UPDATE. Used where a read-then-write must not race a
        concurrent callback. Degrades to a plain read on SQLite, which has no
        row locks and no concurrency in the test suite either."""
        qs = Comparison.objects.filter(id=comparison_id)
        try:
            return qs.select_for_update().first()
        except Exception:
            return qs.first()

    def stale_running(self, cutoff: datetime) -> list[Comparison]:
        return list(
            Comparison.objects.filter(status=RunStatus.RUNNING, updated_at__lt=cutoff)
        )

    def all_running(self) -> list[Comparison]:
        return list(Comparison.objects.running().select_related("dossier"))

    # --- writes --------------------------------------------------------------

    def open_run(self, *, customer, **fields) -> Comparison:
        return self.create(customer=customer, status=RunStatus.QUEUED, **fields)

    def set_status(
        self,
        comparison: Comparison,
        status: str,
        *,
        error_message: str | None = None,
        execution_id: str | None = None,
    ) -> Comparison:
        comparison.status = status
        touched = ["status", "updated_at"]
        if error_message is not None:
            comparison.error_message = (error_message or "")[:2000]
            touched.append("error_message")
        if execution_id is not None:
            comparison.execution_id = (execution_id or "")[:100]
            touched.append("execution_id")
        return self.save(comparison, fields=touched)

    def set_execution_id(self, comparison: Comparison, execution_id: str) -> Comparison:
        comparison.execution_id = (execution_id or "")[:100]
        return self.save(comparison, fields=["execution_id", "updated_at"])


class DossierStore(BaseStore[Dossier]):
    model = Dossier

    def for_comparison(self, comparison) -> Dossier | None:
        comparison_id = getattr(comparison, "id", comparison)
        return self.get(comparison_id=comparison_id)

    def record(
        self, *, comparison: Comparison, payload: dict, sources: list, body_html: str = ""
    ) -> Dossier:
        return self.create(
            comparison=comparison,
            payload=payload,
            sources=sources or [],
            body_html=body_html or "",
        )

    def mark_sending(self, dossier: Dossier) -> Dossier:
        dossier.delivery_status = DeliveryStatus.SENDING
        dossier.delivery_error = ""
        return self.save(dossier, fields=["delivery_status", "delivery_error", "updated_at"])

    def mark_sent(
        self, dossier: Dossier, *, sender: str, message_id: str, note: str = ""
    ) -> Dossier:
        dossier.delivery_status = DeliveryStatus.SENT
        # `note` carries a partial-success caveat, e.g. the PDF was skipped. It
        # is not an error: the message did go out.
        dossier.delivery_error = note or ""
        dossier.delivered_at = timezone.now()
        dossier.delivered_from = sender
        dossier.provider_message_id = (message_id or "")[:255]
        return self.save(
            dossier,
            fields=[
                "delivery_status", "delivery_error", "delivered_at",
                "delivered_from", "provider_message_id", "updated_at",
            ],
        )

    def mark_failed(self, dossier: Dossier, reason: str) -> Dossier:
        dossier.delivery_status = DeliveryStatus.FAILED
        dossier.delivery_error = (reason or "")[:2000]
        return self.save(dossier, fields=["delivery_status", "delivery_error", "updated_at"])
