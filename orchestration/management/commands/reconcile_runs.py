"""Reconcile running comparisons from the command line.

    python manage.py reconcile_runs --once      # one pass, for cron
    python manage.py reconcile_runs             # loop, for a worker container

The same ExecutionReconciler the background thread uses, so the cron path and
the in-process path cannot drift apart.
"""
from __future__ import annotations

import time

from django.conf import settings
from django.core.management.base import BaseCommand

from orchestration.services.reconcile import ExecutionReconciler


class Command(BaseCommand):
    help = "Fail comparison runs that n8n reports as broken, or that never called back."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--once", action="store_true", help="One pass, then exit.")
        parser.add_argument(
            "--interval", type=int, default=None,
            help="Seconds between passes when looping (default RECONCILER_INTERVAL_SECONDS).",
        )

    def handle(self, *args, **options) -> None:
        reconciler = ExecutionReconciler()
        interval = options["interval"] or settings.RECONCILER_INTERVAL_SECONDS

        if reconciler.client.can_query_executions:
            self.stdout.write("Using the n8n executions API for verdicts.")
        else:
            self.stdout.write(self.style.WARNING(
                "No N8N_API_KEY - falling back to the "
                f"{settings.ANALYSIS_RUN_TIMEOUT_MINUTES}-minute timeout rule."
            ))

        if options["once"]:
            self._pass(reconciler)
            return

        self.stdout.write(f"Reconciling every {interval}s. Ctrl-C to stop.")
        while True:
            self._pass(reconciler)
            time.sleep(interval)

    def _pass(self, reconciler: ExecutionReconciler) -> None:
        summary = reconciler.run_once()
        message = f"checked={summary['checked']} failed={summary['failed']}"
        if summary["failed"]:
            self.stdout.write(self.style.WARNING(message))
        else:
            self.stdout.write(message)
