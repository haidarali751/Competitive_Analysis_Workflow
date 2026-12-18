"""Dispatch, and the reconciler that closes runs the callback never did."""
from __future__ import annotations

import pytest
from django.utils import timezone

from comparisons.enums import RunStatus
from orchestration.client import ExecutionState, N8nUnavailable
from orchestration.envelopes import TriggerEnvelopeBuilder
from orchestration.services.dispatch import WorkflowDispatcher
from orchestration.services.reconcile import ExecutionReconciler

pytestmark = pytest.mark.django_db


class FakeClient:
    """Stands in for N8nClient at the same seam the dispatcher uses."""

    def __init__(self, *, execution_id="exec-42", raises=None,
                 state=ExecutionState.UNKNOWN, detail="", can_query=True):
        self.execution_id = execution_id
        self.raises = raises
        self.state = state
        self.detail = detail
        self.can_query_executions = can_query
        self.envelopes: list[dict] = []

    def trigger(self, envelope):
        self.envelopes.append(envelope)
        if self.raises:
            raise self.raises
        return self.execution_id

    def execution_state(self, execution_id):
        return self.state, self.detail


def age(comparison, **delta):
    type(comparison).objects.filter(pk=comparison.pk).update(
        updated_at=timezone.now() - timezone.timedelta(**delta)
    )
    comparison.refresh_from_db()


# --- the trigger envelope ---------------------------------------------------

def test_the_envelope_carries_no_customer_recipient_or_credential(make_comparison):
    comparison = make_comparison(priorities=["pricing"])
    envelope = TriggerEnvelopeBuilder.build(comparison)

    rendered = str(envelope).lower()
    assert "manager@example.com" not in rendered       # the recipient
    assert str(comparison.customer_id) not in rendered  # the customer
    for forbidden in ("token", "secret", "password", "api_key", "apikey"):
        assert forbidden not in rendered

    assert envelope["run_id"] == str(comparison.id)
    assert envelope["priorities"] == ["pricing"]
    assert len(envelope["subjects"]) == 3
    assert [s["role"] for s in envelope["subjects"]] == [
        "customer", "competitor", "competitor"
    ]


def test_the_callback_url_points_at_the_versioned_hook(make_comparison, settings):
    settings.PUBLIC_API_BASE_URL = "http://api.invalid"
    envelope = TriggerEnvelopeBuilder.build(make_comparison())
    assert envelope["callback_url"] == "http://api.invalid/api/v1/hooks/workflow-result"


def test_priorities_are_always_a_list(make_comparison):
    envelope = TriggerEnvelopeBuilder.build(make_comparison(priorities=[]))
    assert envelope["priorities"] == []


# --- dispatch ---------------------------------------------------------------

def test_dispatch_marks_the_run_running_and_stores_the_execution_id(make_comparison):
    comparison = make_comparison(status=RunStatus.QUEUED)
    client = FakeClient(execution_id="exec-7")

    WorkflowDispatcher(client=client).dispatch(comparison.id)

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.RUNNING
    assert comparison.execution_id == "exec-7"
    assert len(client.envelopes) == 1


def test_dispatch_failure_fails_the_run_with_a_readable_reason(make_comparison):
    comparison = make_comparison(status=RunStatus.QUEUED)
    client = FakeClient(raises=N8nUnavailable("Could not connect to n8n: connection refused"))

    WorkflowDispatcher(client=client).dispatch(comparison.id)

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.FAILED
    assert "Could not connect to n8n" in comparison.error_message


def test_dispatch_does_not_clobber_a_run_the_callback_already_completed(
    make_comparison, make_dossier
):
    """The race this ordering exists to prevent.

    The workflow finishes and calls back while the trigger POST is still in
    flight. The dispatcher must keep the execution id and leave the status
    alone, not drag a finished run back to `running`.
    """
    comparison = make_comparison(status=RunStatus.QUEUED)

    class CompletesMidFlight(FakeClient):
        def trigger(self, envelope):
            type(comparison).objects.filter(pk=comparison.pk).update(
                status=RunStatus.COMPLETED
            )
            return "exec-race"

    WorkflowDispatcher(client=CompletesMidFlight()).dispatch(comparison.id)

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.COMPLETED
    assert comparison.execution_id == "exec-race"


def test_dispatch_skips_a_run_that_is_already_final(make_comparison):
    comparison = make_comparison(status=RunStatus.COMPLETED)
    client = FakeClient()
    WorkflowDispatcher(client=client).dispatch(comparison.id)
    assert client.envelopes == []


def test_dispatch_of_an_unknown_run_is_a_no_op(make_comparison):
    client = FakeClient()
    WorkflowDispatcher(client=client).dispatch("11111111-1111-1111-1111-111111111111")
    assert client.envelopes == []


# --- reconciler: n8n has an opinion -----------------------------------------

def test_n8n_reporting_an_error_fails_the_run_with_that_reason(make_comparison):
    comparison = make_comparison(status=RunStatus.RUNNING, execution_id="exec-9")
    client = FakeClient(state=ExecutionState.FAILED, detail="error at node 'Gemini: Synthesize'")

    summary = ExecutionReconciler(client=client).run_once()

    assert summary == {"checked": 1, "failed": 1}
    comparison.refresh_from_db()
    assert comparison.status == RunStatus.FAILED
    assert "Gemini: Synthesize" in comparison.error_message


def test_n8n_reporting_success_without_a_callback_fails_after_the_grace_window(
    make_comparison, settings
):
    settings.RECONCILER_CALLBACK_GRACE_SECONDS = 120
    comparison = make_comparison(status=RunStatus.RUNNING, execution_id="exec-9")
    age(comparison, minutes=10)

    client = FakeClient(state=ExecutionState.SUCCEEDED)
    ExecutionReconciler(client=client).run_once()

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.FAILED
    assert "without delivering a report" in comparison.error_message


def test_success_inside_the_grace_window_is_left_alone(make_comparison, settings):
    """A callback may still be in flight."""
    settings.RECONCILER_CALLBACK_GRACE_SECONDS = 300
    comparison = make_comparison(status=RunStatus.RUNNING, execution_id="exec-9")
    client = FakeClient(state=ExecutionState.SUCCEEDED)

    ExecutionReconciler(client=client).run_once()

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.RUNNING


def test_a_run_n8n_says_is_still_running_survives_its_deadline(make_comparison, settings):
    """A slow but live analysis must not be killed by the clock."""
    settings.ANALYSIS_RUN_TIMEOUT_MINUTES = 15
    comparison = make_comparison(status=RunStatus.RUNNING, execution_id="exec-9")
    age(comparison, minutes=60)

    client = FakeClient(state=ExecutionState.RUNNING)
    ExecutionReconciler(client=client).run_once()

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.RUNNING


# --- reconciler: degraded, with no API key ----------------------------------

def test_without_an_api_key_the_timeout_rule_applies(make_comparison, settings):
    settings.ANALYSIS_RUN_TIMEOUT_MINUTES = 15
    comparison = make_comparison(status=RunStatus.RUNNING, execution_id="exec-9")
    age(comparison, minutes=30)

    client = FakeClient(can_query=False)
    ExecutionReconciler(client=client).run_once()

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.FAILED
    assert "within 15 minutes" in comparison.error_message


def test_without_an_api_key_a_fresh_run_is_untouched(make_comparison, settings):
    settings.ANALYSIS_RUN_TIMEOUT_MINUTES = 15
    comparison = make_comparison(status=RunStatus.RUNNING, execution_id="exec-9")

    ExecutionReconciler(client=FakeClient(can_query=False)).run_once()

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.RUNNING


def test_the_reconciler_never_completes_a_run(make_comparison):
    """Only a callback carries a dossier, so only a callback may complete."""
    comparison = make_comparison(status=RunStatus.RUNNING, execution_id="exec-9")
    ExecutionReconciler(client=FakeClient(state=ExecutionState.SUCCEEDED)).run_once()
    comparison.refresh_from_db()
    assert comparison.status != RunStatus.COMPLETED


def test_queued_and_final_runs_are_not_scanned(make_comparison):
    make_comparison(status=RunStatus.QUEUED)
    make_comparison(status=RunStatus.COMPLETED)
    make_comparison(status=RunStatus.FAILED)
    summary = ExecutionReconciler(client=FakeClient()).run_once()
    assert summary["checked"] == 0


# --- state normalisation ----------------------------------------------------

@pytest.mark.parametrize("payload,expected", [
    ({"status": "success"}, ExecutionState.SUCCEEDED),
    ({"status": "error"}, ExecutionState.FAILED),
    ({"status": "crashed"}, ExecutionState.FAILED),
    ({"status": "canceled"}, ExecutionState.FAILED),
    ({"status": "running"}, ExecutionState.RUNNING),
    ({"status": "waiting"}, ExecutionState.RUNNING),
    ({"finished": True}, ExecutionState.SUCCEEDED),
    ({"finished": False}, ExecutionState.RUNNING),
    ({}, ExecutionState.UNKNOWN),
    (None, ExecutionState.UNKNOWN),
])
def test_execution_state_normalisation(payload, expected):
    assert ExecutionState.from_payload(payload) == expected
