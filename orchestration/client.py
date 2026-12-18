"""The only code that speaks HTTP to n8n.

Two conversations happen here and they are deliberately separate:
  * trigger()       - fire the workflow. Needs no n8n credential: the webhook
                      URL is the capability.
  * get_execution() - ask what happened to a run. Needs the n8n public API key,
                      which is optional; without it the reconciler degrades to
                      a time-based sweep rather than failing.
"""
from __future__ import annotations

import logging

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)


class N8nUnavailable(RuntimeError):
    """n8n could not be reached, or refused the request.

    The message is written to be shown to a customer verbatim, because it ends
    up in `Comparison.error_message` and then on their screen.
    """


class ExecutionState:
    """n8n's execution vocabulary, normalised.

    n8n has used both `finished: bool` and `status: str` across versions, and
    the status strings differ between them. This collapses both into one of
    four answers so the reconciler never has to know which n8n it is talking to.
    """

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"

    _FAILED = {"error", "crashed", "canceled", "cancelled"}
    _RUNNING = {"running", "waiting", "new"}

    @classmethod
    def from_payload(cls, payload: dict) -> str:
        if not isinstance(payload, dict):
            return cls.UNKNOWN
        status = str(payload.get("status") or "").lower()
        if status in cls._FAILED:
            return cls.FAILED
        if status in cls._RUNNING:
            return cls.RUNNING
        if status == "success":
            return cls.SUCCEEDED
        finished = payload.get("finished")
        if finished is True:
            return cls.SUCCEEDED
        if finished is False:
            return cls.RUNNING
        return cls.UNKNOWN


class N8nClient:
    def __init__(
        self,
        webhook_url: str | None = None,
        api_base: str | None = None,
        api_key: str | None = None,
        timeout: int | None = None,
    ) -> None:
        self.webhook_url = (webhook_url if webhook_url is not None
                            else settings.N8N_WEBHOOK_URL)
        self.api_base = (api_base if api_base is not None else settings.N8N_API_BASE).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.N8N_API_KEY
        self.timeout = timeout or settings.N8N_TIMEOUT_SECONDS

    # --- trigger -------------------------------------------------------------

    def trigger(self, envelope: dict) -> str:
        """POST the run to the workflow webhook; return n8n's execution id.

        The workflow answers immediately from its second node, before any
        research starts, so this call returns in milliseconds and never holds a
        request open for the length of an analysis.
        """
        if not self.webhook_url:
            raise N8nUnavailable("No n8n webhook URL is configured")

        run_id = envelope.get("run_id")
        try:
            response = httpx.post(self.webhook_url, json=envelope, timeout=self.timeout)
            response.raise_for_status()
        except httpx.ConnectError as exc:
            logger.error("n8n_connect_failed run=%s", run_id)
            raise N8nUnavailable("Could not connect to n8n: connection refused") from exc
        except httpx.TimeoutException as exc:
            logger.error("n8n_timeout run=%s", run_id)
            raise N8nUnavailable(f"n8n did not respond within {self.timeout}s") from exc
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            logger.error("n8n_http_error run=%s status=%s", run_id, code)
            hint = ""
            if code == 404:
                # By far the most common real failure: the workflow exists but
                # was never activated, so its production webhook is unregistered.
                hint = " - is the workflow active? An inactive workflow has no production webhook."
            raise N8nUnavailable(f"n8n returned HTTP {code}{hint}") from exc
        except httpx.HTTPError as exc:
            logger.error("n8n_request_failed run=%s", run_id)
            raise N8nUnavailable("n8n request failed") from exc

        return self._execution_id_from(response)

    @staticmethod
    def _execution_id_from(response: httpx.Response) -> str:
        if not response.content:
            return ""
        if not response.headers.get("content-type", "").startswith("application/json"):
            return ""
        try:
            body = response.json()
        except ValueError:
            return ""
        if not isinstance(body, dict):
            return ""
        return str(body.get("execution_id") or body.get("executionId") or "")

    # --- executions API ------------------------------------------------------

    @property
    def can_query_executions(self) -> bool:
        return bool(self.api_base and self.api_key)

    def get_execution(self, execution_id: str) -> dict | None:
        """Ask n8n what became of one execution.

        Returns None when we cannot know -- no API key, no id, n8n unreachable,
        or a 404 because execution pruning has already discarded it. None means
        "no opinion", and the caller falls back to the timeout rule rather than
        inventing a verdict.
        """
        if not execution_id or not self.can_query_executions:
            return None

        url = f"{self.api_base}/api/v1/executions/{execution_id}"
        try:
            response = httpx.get(
                url,
                headers={"X-N8N-API-KEY": self.api_key, "Accept": "application/json"},
                params={"includeData": "false"},
                timeout=self.timeout,
            )
        except httpx.HTTPError as exc:
            logger.warning("n8n_execution_lookup_failed id=%s error=%s", execution_id, exc)
            return None

        if response.status_code == 404:
            logger.info("n8n_execution_missing id=%s", execution_id)
            return None
        if response.status_code in (401, 403):
            logger.warning(
                "n8n_api_key_rejected status=%s - reconciler will fall back to the timeout sweep",
                response.status_code,
            )
            return None
        if response.status_code != 200:
            logger.warning("n8n_execution_lookup_status id=%s status=%s",
                           execution_id, response.status_code)
            return None

        try:
            body = response.json()
        except ValueError:
            return None
        return body if isinstance(body, dict) else None

    def execution_state(self, execution_id: str) -> tuple[str, str]:
        """(state, human-readable reason). UNKNOWN when we cannot tell."""
        payload = self.get_execution(execution_id)
        if payload is None:
            return ExecutionState.UNKNOWN, ""
        state = ExecutionState.from_payload(payload)
        reason = ""
        if state == ExecutionState.FAILED:
            reason = str(payload.get("status") or "error")
            node = (payload.get("data") or {}).get("resultData", {}).get("lastNodeExecuted")
            if node:
                reason = f"{reason} at node '{node}'"
        return state, reason
