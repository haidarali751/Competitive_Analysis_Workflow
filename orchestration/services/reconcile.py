"""Catching runs the callback never closed.

The predecessor exposed this as an endpoint that something had to call, and
nothing ever did. Here it is a real poller with two levels of knowledge:

  1. ASK n8n. With the public API key configured we fetch the execution and
     take its verdict, so a workflow that crashed is reported as crashed --
     with the failing node named -- within one tick, not after a 15-minute
     timeout.
  2. FALL BACK to the clock. With no API key, no execution id, or an n8n that
     will not answer, a run older than ANALYSIS_RUN_TIMEOUT_MINUTES is failed
     for exceeding its deadline. That is the predecessor's behaviour, kept
     deliberately: a missing API key should cost accuracy, never liveness.

Nothing here ever marks a run COMPLETED. A completed run needs a dossier, and
only the callback carries one -- an execution that merely finished successfully
without delivering its report is a failure, not a success.
"""
from __future__ import annotations

import time
from datetime import timedelta

from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone

from comparisons.enums import RunStatus
from comparisons.stores import ComparisonStore, DossierStore
from foundation.services import BaseService
from orchestration.client import ExecutionState, N8nClient


class ExecutionReconciler(BaseService):
    def __init__(
        self,
        comparisons: ComparisonStore | None = None,
        dossiers: DossierStore | None = None,
        client: N8nClient | None = None,
    ) -> None:
        super().__init__()
        self.comparisons = comparisons or ComparisonStore()
        self.dossiers = dossiers or DossierStore()
        self._client = client

    @property
    def client(self) -> N8nClient:
        if self._client is None:
            self._client = N8nClient()
        return self._client

    def run_once(self) -> dict:
        """One pass over every running comparison. Returns a small summary."""
        now = timezone.now()
        timeout_cutoff = now - timedelta(minutes=settings.ANALYSIS_RUN_TIMEOUT_MINUTES)
        grace_cutoff = now - timedelta(seconds=settings.RECONCILER_CALLBACK_GRACE_SECONDS)

        checked = failed = 0
        for comparison in self.comparisons.all_running():
            checked += 1
            reason = self._verdict(comparison, timeout_cutoff, grace_cutoff)
            if reason and self._fail(comparison.id, reason):
                failed += 1

        if failed:
            self.log.info("reconciled checked=%s failed=%s", checked, failed)
        return {"checked": checked, "failed": failed}

    # --- deciding ------------------------------------------------------------

    def _verdict(self, comparison, timeout_cutoff, grace_cutoff) -> str | None:
        """The reason to fail this run, or None to leave it alone."""
        state, detail = (ExecutionState.UNKNOWN, "")
        if comparison.execution_id and self.client.can_query_executions:
            state, detail = self.client.execution_state(comparison.execution_id)

        if state == ExecutionState.FAILED:
            # n8n's own verdict, with the failing node named when it gave one.
            return f"the n8n execution failed ({detail})" if detail else "the n8n execution failed"

        if state == ExecutionState.SUCCEEDED:
            # n8n says it finished, but no callback arrived. Allow a grace
            # window for one in flight, then call it lost -- a success with no
            # report is not a success we can show anybody.
            if comparison.updated_at < grace_cutoff:
                return (
                    "the n8n execution finished without delivering a report - "
                    "check the workflow's callback node and N8N_CALLBACK_TOKEN"
                )
            return None

        if state == ExecutionState.RUNNING:
            # Genuinely still working. Let it run past its deadline rather than
            # killing a slow but live analysis.
            return None

        # UNKNOWN: no API key, no execution id, or n8n would not answer.
        if comparison.updated_at < timeout_cutoff:
            return (
                f"no result received within {settings.ANALYSIS_RUN_TIMEOUT_MINUTES} minutes"
            )
        return None

    def _fail(self, comparison_id, reason: str) -> bool:
        with transaction.atomic():
            fresh = self.comparisons.locked_by_id(comparison_id)
            # Re-check under the lock: a callback may have landed between the
            # scan and this write.
            if fresh is None or fresh.status != RunStatus.RUNNING:
                return False
            self.comparisons.set_status(fresh, RunStatus.FAILED, error_message=reason)
            self.log.info("reconciler_failed_run run=%s reason=%s", comparison_id, reason)
            return True

    # --- the old endpoint's job, kept ---------------------------------------

    def sweep_stale(self) -> int:
        """Pure time-based sweep, with no reference to n8n.

        This is what POST /api/v1/hooks/sweep-stalled calls. It still exists
        because an operator with no n8n API key needs a way to clear a stuck
        run by hand, and because the endpoint is part of the inherited contract.
        """
        cutoff = timezone.now() - timedelta(minutes=settings.ANALYSIS_RUN_TIMEOUT_MINUTES)
        expired = 0
        for comparison in self.comparisons.stale_running(cutoff):
            if self._fail(
                comparison.id,
                f"no result received within {settings.ANALYSIS_RUN_TIMEOUT_MINUTES} minutes",
            ):
                expired += 1
        return expired


class ReconcilerLoop:
    """The daemon thread started from OrchestrationConfig.ready()."""

    def __init__(self, interval: int | None = None) -> None:
        self.interval = interval or settings.RECONCILER_INTERVAL_SECONDS
        self.reconciler = ExecutionReconciler()

    def run_forever(self) -> None:
        # One interval of grace before the first pass: at process start the web
        # worker is still binding, and migrations may not have finished.
        time.sleep(min(self.interval, 15))
        while True:
            try:
                close_old_connections()
                self.reconciler.run_once()
            except Exception:
                # A poller that dies on one bad tick is worse than useless:
                # nothing would ever notice it had stopped.
                self.reconciler.log.exception("reconciler_tick_failed")
            finally:
                close_old_connections()
            time.sleep(self.interval)
