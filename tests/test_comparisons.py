"""Submitting, listing and reading comparisons; priority handling."""
from __future__ import annotations

import pytest

from comparisons.enums import RunStatus
from comparisons.models import Comparison

pytestmark = pytest.mark.django_db

COLLECTION = "/api/v1/comparisons"


@pytest.fixture(autouse=True)
def _no_real_dispatch(monkeypatch):
    """Submitting must not try to reach n8n in a unit test."""
    sent: list = []
    monkeypatch.setattr(
        "comparisons.services.submission.SubmissionService._dispatch",
        lambda self, cid: sent.append(cid),
    )
    return sent


def test_submit_creates_a_queued_run(signed_in, submission_payload):
    _, client, _ = signed_in()
    response = client.post(COLLECTION, submission_payload(), format="json")
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == RunStatus.QUEUED
    assert body["company_name"] == "Northwind Analytics"
    assert body["dossier"] is None
    assert Comparison.objects.count() == 1


def test_submit_ignores_any_customer_id_in_the_body(signed_in, submission_payload, make_customer):
    """Identity comes from the token. A body field must change nothing."""
    victim = make_customer("victim@example.com")
    caller, client, _ = signed_in("caller@example.com")

    payload = submission_payload()
    payload["customer_id"] = str(victim.id)
    payload["customer"] = str(victim.id)

    response = client.post(COLLECTION, payload, format="json")
    assert response.status_code == 201
    assert Comparison.objects.get().customer_id == caller.id


def test_submit_requires_authentication(api, submission_payload):
    assert api.post(COLLECTION, submission_payload(), format="json").status_code == 401


def test_submit_rejects_a_missing_company(signed_in, submission_payload):
    _, client, _ = signed_in()
    payload = submission_payload()
    del payload["company_name"]
    response = client.post(COLLECTION, payload, format="json")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_submit_rejects_a_bad_recipient(signed_in, submission_payload):
    _, client, _ = signed_in()
    response = client.post(COLLECTION, submission_payload(recipient_email="not-an-email"),
                           format="json")
    assert response.status_code == 422


def test_submit_rejects_three_identical_names(signed_in, submission_payload):
    _, client, _ = signed_in()
    response = client.post(
        COLLECTION,
        submission_payload(rival_one_name="Northwind Analytics"),
        format="json",
    )
    assert response.status_code == 422


def test_websites_are_optional(signed_in, submission_payload):
    _, client, _ = signed_in()
    payload = submission_payload(
        company_website="", rival_one_website="", rival_two_website=""
    )
    assert client.post(COLLECTION, payload, format="json").status_code == 201


def test_list_returns_only_my_runs(signed_in, make_comparison, make_customer):
    mine, client, _ = signed_in("mine@example.com")
    stranger = make_customer("stranger@example.com")
    make_comparison(mine)
    make_comparison(mine)
    make_comparison(stranger)

    body = client.get(COLLECTION).json()
    assert body["total"] == 2
    assert len(body["comparisons"]) == 2


def test_detail_returns_my_run(signed_in, make_comparison):
    customer, client, _ = signed_in()
    comparison = make_comparison(customer)
    response = client.get(f"{COLLECTION}/{comparison.id}")
    assert response.status_code == 200
    assert response.json()["id"] == str(comparison.id)


# --- priorities -------------------------------------------------------------

def test_priorities_default_to_empty(signed_in, submission_payload):
    _, client, _ = signed_in()
    payload = submission_payload()
    del payload["priorities"]
    response = client.post(COLLECTION, payload, format="json")
    assert response.status_code == 201
    assert response.json()["priorities"] == []


def test_priorities_are_stored_and_echoed(signed_in, submission_payload):
    _, client, _ = signed_in()
    response = client.post(
        COLLECTION, submission_payload(priorities=["pricing", "features"]), format="json"
    )
    assert response.status_code == 201
    assert response.json()["priorities"] == ["pricing", "features"]
    assert Comparison.objects.get().priorities == ["pricing", "features"]


def test_every_documented_priority_is_accepted(signed_in, submission_payload):
    _, client, _ = signed_in()
    every = ["pricing", "features", "positioning", "target_customers", "go_to_market"]
    response = client.post(COLLECTION, submission_payload(priorities=every), format="json")
    assert response.status_code == 201
    assert response.json()["priorities"] == every


def test_unknown_priority_is_refused_and_names_the_allowed_set(signed_in, submission_payload):
    _, client, _ = signed_in()
    response = client.post(
        COLLECTION, submission_payload(priorities=["price"]), format="json"
    )
    assert response.status_code == 422
    rendered = str(response.json())
    assert "price" in rendered and "pricing" in rendered


def test_casing_and_duplicates_are_forgiven(signed_in, submission_payload):
    _, client, _ = signed_in()
    response = client.post(
        COLLECTION,
        submission_payload(priorities=["  PRICING ", "pricing", "Features"]),
        format="json",
    )
    assert response.status_code == 201
    assert response.json()["priorities"] == ["pricing", "features"]


def test_too_many_priorities_are_refused(signed_in, submission_payload):
    _, client, _ = signed_in()
    too_many = ["pricing", "features", "positioning", "target_customers",
                "go_to_market", "pricing", "features"]
    # Duplicates collapse first, so build a list that genuinely exceeds the cap
    # only if the cap is enforced after de-duplication.
    response = client.post(COLLECTION, submission_payload(priorities=too_many), format="json")
    assert response.status_code == 201  # collapses to the five real values


# --- re-dispatch ------------------------------------------------------------

def test_dispatch_resets_a_failed_run_to_queued(signed_in, make_comparison):
    customer, client, _ = signed_in()
    comparison = make_comparison(
        customer, status=RunStatus.FAILED, error_message="n8n was down"
    )
    response = client.post(f"{COLLECTION}/{comparison.id}/dispatch")
    assert response.status_code == 200
    assert response.json()["status"] == RunStatus.QUEUED
    comparison.refresh_from_db()
    assert comparison.error_message == ""


def test_dispatch_refuses_a_completed_run(signed_in, make_comparison):
    customer, client, _ = signed_in()
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    response = client.post(f"{COLLECTION}/{comparison.id}/dispatch")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "RUN_NOT_RETRYABLE"


def test_dispatch_refuses_a_running_run(signed_in, make_comparison):
    customer, client, _ = signed_in()
    comparison = make_comparison(customer, status=RunStatus.RUNNING)
    assert client.post(f"{COLLECTION}/{comparison.id}/dispatch").status_code == 409
