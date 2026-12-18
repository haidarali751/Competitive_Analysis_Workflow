"""The n8n callback and the sweep endpoint.

These are unauthenticated-by-URL but authenticated-by-credential write
endpoints, so most of this file is about what they refuse.
"""
from __future__ import annotations

import json

import pytest
from django.conf import settings
from django.utils import timezone

from comparisons.enums import RunStatus
from comparisons.models import Dossier
from orchestration.guards import HookAuthenticator

pytestmark = pytest.mark.django_db

HOOK = "/api/v1/hooks/workflow-result"
SWEEP = "/api/v1/hooks/sweep-stalled"
# Read from settings rather than hardcoded, so the suite also runs under
# config.settings.dev against the real .env, where the token differs.
TOKEN = settings.N8N_CALLBACK_TOKEN


def post_hook(api, body: dict, *, token: str | None = TOKEN, signature: str | None = None):
    headers = {}
    if token is not None:
        headers["HTTP_X_CALLBACK_TOKEN"] = token
    if signature is not None:
        headers["HTTP_X_SIGNATURE"] = signature
    return api.post(HOOK, data=json.dumps(body),
                    content_type="application/json", **headers)


def completed_body(run_id, payload, sources):
    return {"run_id": str(run_id), "status": "completed",
            "report": {"payload": payload, "sources": sources}}


# --- authentication ---------------------------------------------------------

def test_no_credential_is_401(api, make_comparison, valid_report, report_sources):
    comparison = make_comparison(status=RunStatus.RUNNING)
    response = post_hook(api, completed_body(comparison.id, valid_report(), report_sources),
                         token=None)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "CALLBACK_UNAUTHENTICATED"
    comparison.refresh_from_db()
    assert comparison.status == RunStatus.RUNNING  # nothing happened


def test_wrong_token_is_401(api, make_comparison, valid_report, report_sources):
    comparison = make_comparison(status=RunStatus.RUNNING)
    response = post_hook(api, completed_body(comparison.id, valid_report(), report_sources),
                         token="not-the-token")
    assert response.status_code == 401


def test_rejected_before_the_body_is_parsed(api):
    """An anonymous caller must not learn what a valid body looks like.

    Deliberate non-JSON: if the gate ran after parsing, this would answer 400
    INVALID_PAYLOAD and tell the caller the endpoint expects JSON.
    """
    response = api.post(HOOK, data=b"<<<not json at all>>>",
                        content_type="application/json")
    assert response.status_code == 401
    assert "PAYLOAD" not in response.json()["error"]["code"]


def test_a_valid_hmac_signature_is_accepted_without_a_token(
    api, make_comparison, valid_report, report_sources
):
    comparison = make_comparison(status=RunStatus.RUNNING)
    body = completed_body(comparison.id, valid_report(), report_sources)
    raw = json.dumps(body).encode()
    response = api.post(HOOK, data=raw, content_type="application/json",
                        HTTP_X_SIGNATURE=HookAuthenticator.sign(raw))
    assert response.status_code == 200
    comparison.refresh_from_db()
    assert comparison.status == RunStatus.COMPLETED


def test_a_signature_over_different_bytes_is_refused(api, make_comparison, valid_report,
                                                     report_sources):
    comparison = make_comparison(status=RunStatus.RUNNING)
    body = completed_body(comparison.id, valid_report(), report_sources)
    signature = HookAuthenticator.sign(b'{"run_id":"something-else"}')
    response = post_hook(api, body, token=None, signature=signature)
    assert response.status_code == 401


def test_the_hook_fails_closed_when_no_token_is_configured(
    api, settings, make_comparison, valid_report, report_sources
):
    settings.N8N_CALLBACK_TOKEN = ""
    settings.N8N_CALLBACK_SECRET = ""
    comparison = make_comparison(status=RunStatus.RUNNING)
    response = post_hook(api, completed_body(comparison.id, valid_report(), report_sources),
                         token="")
    assert response.status_code == 401


# --- payload handling -------------------------------------------------------

def test_body_must_be_a_json_object(api):
    response = api.post(HOOK, data=json.dumps([1, 2, 3]),
                        content_type="application/json",
                        HTTP_X_CALLBACK_TOKEN=TOKEN)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_PAYLOAD"


def test_unknown_run_is_404(api, valid_report, report_sources):
    body = completed_body("11111111-1111-1111-1111-111111111111",
                          valid_report(), report_sources)
    response = post_hook(api, body)
    assert response.status_code == 404


def test_completed_without_a_report_is_refused(api, make_comparison):
    comparison = make_comparison(status=RunStatus.RUNNING)
    response = post_hook(api, {"run_id": str(comparison.id), "status": "completed"})
    assert response.status_code == 400


# --- the happy path ---------------------------------------------------------

def test_valid_callback_completes_the_run(api, make_comparison, valid_report, report_sources):
    comparison = make_comparison(status=RunStatus.RUNNING)
    response = post_hook(api, completed_body(comparison.id, valid_report(), report_sources))
    assert response.status_code == 200
    assert response.json()["status"] == "completed"

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.COMPLETED
    dossier = Dossier.objects.get(comparison=comparison)
    assert dossier.payload["executive_summary"]
    assert len(dossier.sources) == 3


def test_a_queued_run_may_complete_directly(api, make_comparison, valid_report, report_sources):
    """The callback can outrun the dispatcher's `running` write."""
    comparison = make_comparison(status=RunStatus.QUEUED)
    response = post_hook(api, completed_body(comparison.id, valid_report(), report_sources))
    assert response.status_code == 200
    comparison.refresh_from_db()
    assert comparison.status == RunStatus.COMPLETED


def test_replay_is_ignored_and_leaves_one_dossier(
    api, make_comparison, valid_report, report_sources
):
    comparison = make_comparison(status=RunStatus.RUNNING)
    body = completed_body(comparison.id, valid_report(), report_sources)

    first = post_hook(api, body)
    second = post_hook(api, body)

    assert first.json()["status"] == "completed"
    assert second.status_code == 200
    assert second.json()["status"] == "ignored"
    assert second.json()["reason"] == "already final"
    assert Dossier.objects.filter(comparison=comparison).count() == 1


def test_a_failed_callback_records_the_reason(api, make_comparison):
    comparison = make_comparison(status=RunStatus.RUNNING)
    response = post_hook(api, {
        "run_id": str(comparison.id), "status": "failed",
        "error": "Gemini rejected the synthesis request: 400 invalid argument",
    })
    assert response.status_code == 200
    comparison.refresh_from_db()
    assert comparison.status == RunStatus.FAILED
    assert "Gemini" in comparison.error_message
    assert not Dossier.objects.filter(comparison=comparison).exists()


def test_a_callback_cannot_reopen_a_completed_run(
    api, make_comparison, make_dossier, valid_report, report_sources
):
    comparison = make_comparison(status=RunStatus.COMPLETED)
    make_dossier(comparison)
    response = post_hook(api, {"run_id": str(comparison.id), "status": "failed",
                               "error": "late failure"})
    assert response.json()["status"] == "ignored"
    comparison.refresh_from_db()
    assert comparison.status == RunStatus.COMPLETED


# --- report validation ------------------------------------------------------

@pytest.mark.parametrize(
    "mutate,expected_fragment",
    [
        (lambda r: r.update({"executive_summary": ""}), "missing or empty sections"),
        (lambda r: r.update({"comparison": r["comparison"][:2]}), "3 entries"),
        (lambda r: [e.update({"role": "competitor"}) for e in r["comparison"]],
         "exactly one entry as the customer"),
        (lambda r: r["comparison"][0].update({"pricing": "a string, not a claim"}),
         "not a supported claim"),
    ],
)
def test_a_malformed_report_fails_the_run(
    api, make_comparison, valid_report, report_sources, mutate, expected_fragment
):
    comparison = make_comparison(status=RunStatus.RUNNING)
    report = valid_report()
    mutate(report)

    response = post_hook(api, completed_body(comparison.id, report, report_sources))
    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert expected_fragment in response.json()["reason"]

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.FAILED
    # A bad report is never stored as a quiet success.
    assert not Dossier.objects.filter(comparison=comparison).exists()


def test_invented_citations_are_dropped(api, make_comparison, valid_report, report_sources):
    comparison = make_comparison(status=RunStatus.RUNNING)
    report = valid_report()
    report["comparison"][0]["pricing"] = {
        "value": "\u20b9999/month",
        "support": "sourced",
        "source_urls": ["https://northwind.example.com/pricing",
                        "https://totally-made-up.example.net/invented"],
    }
    post_hook(api, completed_body(comparison.id, report, report_sources))

    stored = Dossier.objects.get(comparison=comparison).payload
    urls = stored["comparison"][0]["pricing"]["source_urls"]
    assert urls == ["https://northwind.example.com/pricing"]


def test_a_claim_that_loses_every_citation_is_demoted(
    api, make_comparison, valid_report, report_sources
):
    comparison = make_comparison(status=RunStatus.RUNNING)
    report = valid_report()
    report["comparison"][0]["pricing"] = {
        "value": "\u20b9999/month", "support": "sourced",
        "source_urls": ["https://invented.example.net/a"],
    }
    post_hook(api, completed_body(comparison.id, report, report_sources))

    pricing = Dossier.objects.get(comparison=comparison).payload["comparison"][0]["pricing"]
    assert pricing["support"] == "inferred"
    assert pricing["source_urls"] == []


def test_judgements_never_gain_a_support_marker(
    api, make_comparison, valid_report, report_sources
):
    comparison = make_comparison(status=RunStatus.RUNNING)
    post_hook(api, completed_body(comparison.id, valid_report(), report_sources))
    entry = Dossier.objects.get(comparison=comparison).payload["comparison"][0]
    assert entry["strengths"] == ["Fast onboarding"]
    assert all(isinstance(s, str) for s in entry["strengths"])


# --- the sweep endpoint -----------------------------------------------------

def test_sweep_requires_a_signature_not_a_token(api):
    assert api.post(SWEEP, data=b"{}", content_type="application/json",
                    HTTP_X_CALLBACK_TOKEN=TOKEN).status_code == 401


def test_sweep_fails_a_run_that_never_called_back(api, make_comparison, settings):
    settings.ANALYSIS_RUN_TIMEOUT_MINUTES = 15
    comparison = make_comparison(status=RunStatus.RUNNING)
    # Age it past the deadline without touching auto_now.
    type(comparison).objects.filter(pk=comparison.pk).update(
        updated_at=timezone.now() - timezone.timedelta(minutes=30)
    )

    raw = b"{}"
    response = api.post(SWEEP, data=raw, content_type="application/json",
                        HTTP_X_SIGNATURE=HookAuthenticator.sign(raw))
    assert response.status_code == 200
    assert response.json()["expired"] == 1

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.FAILED
    assert "within 15 minutes" in comparison.error_message


def test_sweep_leaves_a_fresh_run_alone(api, make_comparison):
    comparison = make_comparison(status=RunStatus.RUNNING)
    raw = b"{}"
    response = api.post(SWEEP, data=raw, content_type="application/json",
                        HTTP_X_SIGNATURE=HookAuthenticator.sign(raw))
    assert response.json()["expired"] == 0
    comparison.refresh_from_db()
    assert comparison.status == RunStatus.RUNNING
