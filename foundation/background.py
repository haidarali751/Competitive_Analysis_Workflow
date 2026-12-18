"""ThreadTaskRunner: fire-and-forget work, without dragging in a broker.

Django has no equivalent of FastAPI's BackgroundTasks, and the brief rules out a
production platform, so Celery and Redis would be ceremony for one job: POST to
n8n without making the client wait for it.

Two things this must get right that a bare Thread would not:
  * a worker thread gets its own database connection, and leaving it open leaks
    a Postgres backend per task -- close_old_connections() on both ends;
  * an exception in a worker must be logged, not swallowed into a dead Future
    nobody awaits.
"""
from __future__ import annotations

import atexit
import logging
from concurrent.futures import ThreadPoolExecutor

from django.db import close_old_connections

logger = logging.getLogger(__name__)


class ThreadTaskRunner:
    """A small, process-wide pool. Use the module-level `tasks` instance."""

    def __init__(self, max_workers: int = 4, name: str = "bg") -> None:
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix=name)
        self._eager = False
        atexit.register(self.shutdown)

    def set_eager(self, eager: bool) -> None:
        """Run inline instead of on a thread. Tests want determinism, not speed."""
        self._eager = eager

    def submit(self, fn, *args, **kwargs):
        if self._eager:
            return self._invoke(fn, *args, **kwargs)
        return self._pool.submit(self._invoke, fn, *args, **kwargs)

    def _invoke(self, fn, *args, **kwargs):
        close_old_connections()
        try:
            return fn(*args, **kwargs)
        except Exception:
            # Nobody is awaiting this Future, so an unlogged exception would
            # vanish completely and the run would simply never leave `queued`.
            logger.exception("background_task_failed fn=%s", getattr(fn, "__name__", fn))
            return None
        finally:
            close_old_connections()

    def shutdown(self) -> None:
        try:
            self._pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass


tasks = ThreadTaskRunner()
