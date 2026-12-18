"""Emailing a finished dossier from the customer's own account.

Two rules shape this whole class:

  1. Delivery status never changes run status. A bounced email does not
     un-complete an analysis -- the report is still valid and still readable.
  2. We never report an email as sent when it was not. The row goes to
     `sending` before the attempt and only reaches `sent` after the provider
     returns a message id.
"""
from __future__ import annotations

from comparisons.enums import RunStatus
from comparisons.naming import filename_stem, subtitle_for
from comparisons.rendering.print import DossierPdfRenderer, ReportRenderError
from comparisons.rendering.web import EmailFragmentRenderer
from comparisons.stores import ComparisonStore, DossierStore
from delivery.base import Attachment
from foundation.errors import AppError, Conflict, NotFound
from foundation.services import BaseService
from mailboxes.services.linking import MailboxLinkingService


class DossierDeliveryService(BaseService):
    def __init__(
        self,
        comparisons: ComparisonStore | None = None,
        dossiers: DossierStore | None = None,
        mailboxes: MailboxLinkingService | None = None,
    ) -> None:
        super().__init__()
        self.comparisons = comparisons or ComparisonStore()
        self.dossiers = dossiers or DossierStore()
        self.mailboxes = mailboxes or MailboxLinkingService()

    def deliver(self, customer, comparison_id) -> dict:
        """Checks run in a deliberate order, so each refusal names its TRUE reason.

        Exists-and-yours, then finished, then has a report, then has a mailbox,
        then recipient differs from sender. Checking in any other order would
        report the first condition reached rather than the real obstacle.
        """
        comparison = self.comparisons.for_customer(customer, comparison_id)
        if comparison is None:
            raise NotFound("Analysis not found", code="RUN_NOT_FOUND")

        if comparison.status != RunStatus.COMPLETED:
            raise Conflict(
                f"Analysis is {comparison.status} - only a completed analysis can be emailed",
                code="RUN_NOT_COMPLETED",
            )

        dossier = self.dossiers.for_comparison(comparison)
        if dossier is None:
            raise NotFound("No report is stored for this analysis", code="DOSSIER_NOT_READY")

        # Raises before anything is marked `sending` if no mailbox is linked.
        self.mailboxes.require_mailbox(customer)

        html_body = dossier.body_html or EmailFragmentRenderer(
            dossier.payload, dossier.sources
        ).render()

        attachments, note = self._attachments_for(comparison, dossier)

        self.dossiers.mark_sending(dossier)
        try:
            sender, message_id = self.mailboxes.send(
                customer,
                recipient=comparison.recipient_email,
                subject=f"Competitive analysis: {comparison.company_name}",
                html_body=html_body,
                attachments=attachments,
            )
        except AppError as exc:
            # The run stays `completed`. Only delivery failed, and the report
            # is still there to read and to retry sending.
            self.dossiers.mark_failed(dossier, exc.message)
            self.log.warning(
                "delivery_failed run=%s code=%s", comparison.id, exc.code
            )
            raise

        self.dossiers.mark_sent(
            dossier, sender=sender, message_id=message_id, note=note
        )
        self.log.info(
            "delivery_sent run=%s sender=%s message_id=%s",
            comparison.id, sender, message_id,
        )
        return {
            "comparison_id": str(comparison.id),
            "delivery_status": "sent",
            "sender_email": sender,
            "recipient_email": comparison.recipient_email,
            "provider_message_id": message_id,
            "delivery_error": None,
            "note": note or None,
        }

    def _attachments_for(self, comparison, dossier) -> tuple[list[Attachment], str]:
        """The PDF is a convenience copy of the same body.

        If it cannot be produced we send the HTML anyway and say so: a delivery
        that loses an attachment is far better than a delivery that does not
        happen.
        """
        try:
            pdf = DossierPdfRenderer(
                dossier.payload,
                dossier.sources,
                title=comparison.company_name,
                subtitle=subtitle_for(
                    comparison.company_name, dossier.created_at, dossier.source_count
                ),
            ).render()
        except (ReportRenderError, ValueError) as exc:
            self.log.warning("pdf_skipped run=%s error=%s", comparison.id, exc)
            return [], f"PDF attachment skipped: {exc}"

        filename = f"{filename_stem(comparison.company_name)}.pdf"
        return [Attachment(data=pdf, filename=filename)], ""
