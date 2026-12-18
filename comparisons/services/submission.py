"""Creating, reading and re-running a comparison.

Every method takes the authenticated customer as its first argument and reads
only through `ComparisonStore.for_customer`. There is no code path in this
class that can reach another customer's row, which is the property the brief
asks to be demonstrable.
"""
from __future__ import annotations

from comparisons.enums import RunStatus
from comparisons.models import Comparison
from comparisons.presenters import ComparisonPresenter, DossierPresenter
from comparisons.stores import ComparisonStore, DossierStore
from foundation.background import tasks
from foundation.config import n8n_enabled
from foundation.errors import Conflict, NotFound
from foundation.services import BaseService


class SubmissionService(BaseService):
    def __init__(
        self,
        comparisons: ComparisonStore | None = None,
        dossiers: DossierStore | None = None,
    ) -> None:
        super().__init__()
        self.comparisons = comparisons or ComparisonStore()
        self.dossiers = dossiers or DossierStore()

    # --- create --------------------------------------------------------------

    def submit(self, customer, data: dict) -> dict:
        comparison = self.comparisons.open_run(
            customer=customer,
            company_name=data["company_name"],
            company_website=data.get("company_website", ""),
            rival_one_name=data["rival_one_name"],
            rival_one_website=data.get("rival_one_website", ""),
            rival_two_name=data["rival_two_name"],
            rival_two_website=data.get("rival_two_website", ""),
            recipient_email=data["recipient_email"],
            priorities=list(data.get("priorities") or []),
        )
        self.log.info(
            "comparison_submitted run=%s customer=%s", comparison.id, customer.id
        )
        self._dispatch(comparison.id)
        return ComparisonPresenter.one(comparison)

    def _dispatch(self, comparison_id) -> None:
        """Hand off to the background runner, if n8n is configured at all.

        Imported here rather than at module scope: the orchestration package
        pulls in httpx and the n8n client, and the read-only paths above have
        no business loading either.
        """
        if not n8n_enabled():
            self.log.warning(
                "n8n_not_configured run=%s - the run will stay queued", comparison_id
            )
            return
        from orchestration.services.dispatch import WorkflowDispatcher

        tasks.submit(WorkflowDispatcher().dispatch, comparison_id)

    # --- read ----------------------------------------------------------------

    def list_for(self, customer) -> dict:
        return ComparisonPresenter.many(self.comparisons.list_for_customer(customer))

    def detail(self, customer, comparison_id) -> dict:
        return ComparisonPresenter.one(self._own_or_404(customer, comparison_id))

    def dossier(self, customer, comparison_id) -> dict:
        _, dossier = self._own_with_dossier_or_404(customer, comparison_id)
        return DossierPresenter.full(dossier)

    # --- re-run --------------------------------------------------------------

    def redispatch(self, customer, comparison_id) -> dict:
        """Retry a failed run.

        `failed -> running` is not a legal move, so a retry passes back through
        `queued`. That is not bureaucracy: it means the retry goes through the
        identical guards as the original dispatch, including the re-read that
        protects against a fast callback.
        """
        comparison = self._own_or_404(customer, comparison_id)

        if comparison.status in (RunStatus.RUNNING, RunStatus.COMPLETED):
            raise Conflict(
                f"Analysis is {comparison.status} and cannot be re-run",
                code="RUN_NOT_RETRYABLE",
            )

        if comparison.status == RunStatus.FAILED:
            self.comparisons.set_status(
                comparison, RunStatus.QUEUED, error_message="", execution_id=""
            )

        self._dispatch(comparison.id)
        comparison.refresh_from_db()
        return ComparisonPresenter.one(comparison)

    # --- shared lookups ------------------------------------------------------

    def _own_or_404(self, customer, comparison_id) -> Comparison:
        """404, never 403.

        A 403 would confirm that someone else's id is real. An invisible row
        tells a probing caller nothing at all, which is why every lookup in
        this service goes through here.
        """
        comparison = self.comparisons.for_customer(customer, comparison_id)
        if comparison is None:
            raise NotFound("Analysis not found", code="RUN_NOT_FOUND")
        return comparison

    def _own_with_dossier_or_404(self, customer, comparison_id):
        comparison = self._own_or_404(customer, comparison_id)
        dossier = self.dossiers.for_comparison(comparison)
        if dossier is None:
            raise NotFound(
                f"No report yet - the analysis is {comparison.status}",
                code="DOSSIER_NOT_READY",
            )
        return comparison, dossier
