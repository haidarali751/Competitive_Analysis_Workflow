"""Customer A must never reach, use or influence customer B's anything.

This is the highest-weighted requirement in the brief, so it gets its own file
rather than being scattered through the others. Every assertion here is 404
rather than 403 on purpose: a 403 would confirm that the other customer's id
is real.
"""
from __future__ import annotations

import pytest

from comparisons.enums import RunStatus
from comparisons.models import Comparison
from mailboxes.models import Mailbox

pytestmark = pytest.mark.django_db

COLLECTION = "/api/v1/comparisons"


@pytest.fixture
def two_customers(signed_in):
    alice, alice_client, _ = signed_in("alice@example.com")
    bob, bob_client, _ = signed_in("bob@example.com")
    return (alice, alice_client), (bob, bob_client)


def test_a_cannot_read_bs_run(two_customers, make_comparison):
    (_, alice_client), (bob, _) = two_customers
    bobs = make_comparison(bob)
    response = alice_client.get(f"{COLLECTION}/{bobs.id}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "RUN_NOT_FOUND"


def test_a_cannot_read_bs_dossier_in_any_format(two_customers, make_comparison, make_dossier):
    (_, alice_client), (bob, _) = two_customers
    bobs = make_comparison(bob, status=RunStatus.COMPLETED)
    make_dossier(bobs)

    for suffix in ("/dossier", "/dossier.html", "/dossier.pdf"):
        response = alice_client.get(f"{COLLECTION}/{bobs.id}{suffix}")
        assert response.status_code == 404, suffix


def test_a_cannot_redispatch_bs_run(two_customers, make_comparison):
    (_, alice_client), (bob, _) = two_customers
    bobs = make_comparison(bob, status=RunStatus.FAILED)
    assert alice_client.post(f"{COLLECTION}/{bobs.id}/dispatch").status_code == 404
    bobs.refresh_from_db()
    assert bobs.status == RunStatus.FAILED  # untouched


def test_a_cannot_deliver_bs_dossier(two_customers, make_comparison, make_dossier, make_mailbox):
    (alice, alice_client), (bob, _) = two_customers
    make_mailbox(alice, "alice-sender@example.com")
    make_mailbox(bob, "bob-sender@example.com")

    bobs = make_comparison(bob, status=RunStatus.COMPLETED)
    make_dossier(bobs)

    response = alice_client.post(f"{COLLECTION}/{bobs.id}/deliver")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "RUN_NOT_FOUND"


def test_a_cannot_see_bs_mailbox(two_customers, make_mailbox):
    (_, alice_client), (bob, _) = two_customers
    make_mailbox(bob, "bob-sender@example.com")

    body = alice_client.get("/api/v1/mailboxes/current").json()
    assert body["connected"] is False
    assert "bob-sender@example.com" not in str(body)


def test_a_disconnecting_does_not_touch_bs_mailbox(two_customers, make_mailbox):
    (alice, alice_client), (bob, _) = two_customers
    make_mailbox(alice, "alice-sender@example.com")
    bobs_mailbox = make_mailbox(bob, "bob-sender@example.com")

    alice_client.delete("/api/v1/mailboxes/current")

    bobs_mailbox.refresh_from_db()
    assert bobs_mailbox.is_active is True


def test_the_list_endpoint_never_leaks_another_customer(two_customers, make_comparison):
    (_, alice_client), (bob, _) = two_customers
    make_comparison(bob, company_name="Bob Secret Corp")
    body = alice_client.get(COLLECTION).json()
    assert body["total"] == 0
    assert "Bob Secret Corp" not in str(body)


def test_two_customers_may_connect_the_same_address_independently(
    two_customers, make_mailbox
):
    """The unique constraint is per (customer, sender), not global."""
    (alice, _), (bob, _) = two_customers
    make_mailbox(alice, "shared@example.com")
    make_mailbox(bob, "shared@example.com")
    assert Mailbox.objects.filter(sender_email="shared@example.com").count() == 2


def test_the_queryset_boundary_itself(make_customer, make_comparison):
    """Directly exercise owned_by: the method every scoped read depends on."""
    alice = make_customer("alice2@example.com")
    bob = make_customer("bob2@example.com")
    make_comparison(alice)
    bobs = make_comparison(bob)

    assert Comparison.objects.owned_by(alice).count() == 1
    assert Comparison.objects.owned_by(alice).filter(id=bobs.id).count() == 0
    assert Comparison.objects.owned_by(bob).filter(id=bobs.id).count() == 1
