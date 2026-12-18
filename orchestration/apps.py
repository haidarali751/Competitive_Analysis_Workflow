import logging
import os
import sys
import threading

from django.apps import AppConfig
from django.conf import settings

logger = logging.getLogger(__name__)

# Commands that must not start a background poller: one-shot work, or work that
# would be duplicated by the server process they prepare.
_NO_RECONCILER = {
    "migrate", "makemigrations", "test", "shell", "collectstatic",
    "check", "createsuperuser", "reconcile_runs", "showmigrations", "sqlmigrate",
}


class OrchestrationConfig(AppConfig):
    name = "orchestration"
    verbose_name = "n8n workflow orchestration"

    def ready(self) -> None:
        if not getattr(settings, "RECONCILER_ENABLED", False):
            return
        if len(sys.argv) > 1 and sys.argv[1] in _NO_RECONCILER:
            return
        # runserver's autoreloader runs ready() in both the parent and the child.
        # Only the child sets RUN_MAIN=true, so this keeps it to one poller.
        if os.environ.get("RUN_MAIN") == "false":
            return
        self._start_reconciler()

    def _start_reconciler(self) -> None:
        from orchestration.services.reconcile import ReconcilerLoop

        thread = threading.Thread(
            target=ReconcilerLoop().run_forever,
            name="execution-reconciler",
            daemon=True,
        )
        thread.start()
        logger.info(
            "reconciler_started interval=%ss",
            getattr(settings, "RECONCILER_INTERVAL_SECONDS", 60),
        )
