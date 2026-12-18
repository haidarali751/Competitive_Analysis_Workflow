"""Handing a run to n8n, without letting a fast callback lose a race.

The sequence is: read, POST, re-read, write. The re-read is the whole point.
On loopback the workflow can finish and call back inside the few milliseconds
the POST takes, so by the time we are ready to write `running` the row may
already say `completed`. Writing blindly would drag a finished run backwards
and strand it until the reconciler failed it -- which is exactly the bug this
ordering exists to prevent.
"""
from __future__ import annotations

from django.db import transaction

from comparisons.enums import RunStatus
from comparisons.machines import RunStateMachine
from comparisons.stores import ComparisonStore
from foundation.services import BaseService
from orchestration.client import N8nClient, N8nUnavailable
from orchestration.envelopes import TriggerEnvelopeBuilder


class WorkflowDispatcher(BaseService):
    def __init__(
        self,
        comparisons: ComparisonStore | None = None,
        client: N8nClient | None = None,
    ) -> None:
        super().__init__()
        self.comparisons = comparisons or ComparisonStore()
        self._client = client

    @property
    def client(self) -> N8nClient:
        # Built lazily so settings changed by a test are picked up.
        if self._client is None:
            self._client = N8nClient()
        return self._client

    def dispatch(self, comparison_id) -> None:
        """Entry point for the background runner. Never raises: there is no
        caller to catch it, and the outcome belongs in the row, not a traceback."""
        comparison = self.comparisons.by_id(comparison_id)
        if comparison is None:
            self.log.warning("dispatch_unknown_run id=%s", comparison_id)
            return

        if not RunStateMachine.can(comparison.status, RunStatus.RUNNING):
            self.log.info(
                "dispatch_skipped run=%s status=%s", comparison_id, comparison.status
            )
            return

        envelope = TriggerEnvelopeBuilder.build(comparison)

        try:
            execution_id = self.client.trigger(envelope)
        except N8nUnavailable as exc:
            self._fail(comparison_id, str(exc))
            self.log.error("dispatch_failed run=%s reason=%s", comparison_id, exc)
            return

        self._record_started(comparison_id, execution_id)

    # --- writes --------------------------------------------------------------

    def _record_started(self, comparison_id, execution_id: str) -> None:
        with transaction.atomic():
            fresh = self.comparisons.locked_by_id(comparison_id)
            if fresh is None:
                return
            if RunStateMachine.can(fresh.status, RunStatus.RUNNING):
                self.comparisons.set_status(
                    fresh, RunStatus.RUNNING, execution_id=execution_id, error_message=""
                )
                self.log.info(
                    "dispatch_running run=%s execution=%s", comparison_id, execution_id or "-"
                )
            else:
                # The callback beat us. Keep the execution id -- the reconciler
                # and the demo both want it -- but do not touch the status.
                if execution_id:
                    self.comparisons.set_execution_id(fresh, execution_id)
                self.log.info(
                    "dispatch_outraced run=%s status=%s", comparison_id, fresh.status
                )

    def _fail(self, comparison_id, reason: str) -> None:
        with transaction.atomic():
            fresh = self.comparisons.locked_by_id(comparison_id)
            if fresh is None or fresh.is_final:
                return
            self.comparisons.set_status(fresh, RunStatus.FAILED, error_message=reason)
