"""Receiving the workflow's result.

Everything about this path assumes a hostile or confused caller:
  * it is authenticated before the body is parsed, so an anonymous request
    learns nothing about the payload schema;
  * it resolves ownership from our own database, never from the payload;
  * a replay is a normal event -- webhooks retry -- so it is answered 200
    "ignored", not 4xx;
  * a report that does not validate FAILS the run instead of being stored.
"""
from __future__ import annotations

from django.db import transaction

from comparisons.enums import RunStatus
from comparisons.machines import RunStateMachine
from comparisons.rendering.guards import DossierValidator
from comparisons.stores import ComparisonStore, DossierStore
from foundation.errors import NotFound, Unauthorized
from foundation.services import BaseService
from orchestration.guards import HookAuthenticator

MAX_ERROR_CHARS = 500


class WorkflowResultIngestor(BaseService):
    def __init__(
        self,
        comparisons: ComparisonStore | None = None,
        dossiers: DossierStore | None = None,
    ) -> None:
        super().__init__()
        self.comparisons = comparisons or ComparisonStore()
        self.dossiers = dossiers or DossierStore()

    def authenticate(self, raw_body: bytes, *, token: str | None, signature: str | None) -> None:
        if not HookAuthenticator.accepts(raw_body, token=token, signature=signature):
            raise Unauthorized(
                "Callback requires a valid X-Callback-Token or X-Signature",
                code="CALLBACK_UNAUTHENTICATED",
            )

    @transaction.atomic
    def ingest(self, payload: dict) -> dict:
        run_id = payload.get("run_id")
        comparison = self.comparisons.locked_by_id(run_id) if run_id else None
        if comparison is None:
            self.log.warning("callback_unknown_run id=%s", run_id)
            raise NotFound("Analysis not found", code="RUN_NOT_FOUND")

        # Idempotent by design: n8n retries, and a retry must not produce a
        # second dossier or an error the sender will keep retrying against.
        if comparison.is_final or self.dossiers.for_comparison(comparison) is not None:
            return {"status": "ignored", "reason": "already final",
                    "run_id": str(comparison.id)}

        reported = payload.get("status")
        if not RunStateMachine.can(comparison.status, reported):
            self.log.warning(
                "callback_illegal_transition run=%s from=%s to=%s",
                comparison.id, comparison.status, reported,
            )
            return {
                "status": "ignored",
                "reason": f"cannot move from {comparison.status} to {reported}",
                "run_id": str(comparison.id),
            }

        if reported == RunStatus.FAILED:
            return self._record_failure(comparison, payload.get("error"))

        return self._record_success(comparison, payload.get("report") or {})

    # --- outcomes ------------------------------------------------------------

    def _record_failure(self, comparison, error) -> dict:
        reason = (str(error) if error else "unknown error")[:MAX_ERROR_CHARS]
        self.comparisons.set_status(comparison, RunStatus.FAILED, error_message=reason)
        self.log.info("callback_failed run=%s reason=%s", comparison.id, reason)
        return {"status": "failed", "run_id": str(comparison.id), "reason": reason}

    def _record_success(self, comparison, report: dict) -> dict:
        payload = report.get("payload") if isinstance(report, dict) else None
        if not isinstance(payload, dict) or not payload:
            return self._reject(comparison, "callback carried no report payload")

        problem = DossierValidator.problem(payload)
        if problem:
            return self._reject(
                comparison, f"callback payload did not match the report schema: {problem}"
            )

        sources = report.get("sources") or []
        if not isinstance(sources, list):
            sources = []

        # The model does not get to invent a citation.
        payload = DossierValidator.scrub(
            payload, [s.get("url") for s in sources if isinstance(s, dict)]
        )

        # Rendered lazily, not here: keeping the callback body small and the
        # HTML regenerable means a layout fix never costs another research run.
        self.dossiers.record(
            comparison=comparison, payload=payload, sources=sources, body_html=""
        )
        self.comparisons.set_status(comparison, RunStatus.COMPLETED, error_message="")
        self.log.info(
            "callback_completed run=%s sources=%s", comparison.id, len(sources)
        )
        return {"status": "completed", "run_id": str(comparison.id)}

    def _reject(self, comparison, reason: str) -> dict:
        self.comparisons.set_status(comparison, RunStatus.FAILED, error_message=reason)
        self.log.warning("callback_rejected run=%s reason=%s", comparison.id, reason)
        return {"status": "failed", "run_id": str(comparison.id), "reason": reason}
