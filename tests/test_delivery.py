"""Emailing a dossier from the customer's own account.

The centrepiece is test_two_customers_send_from_their_own_accounts: the brief's
most heavily weighted requirement, and the one a single shared sender would
fail.
"""
from __future__ import annotations

import pytest

from comparisons.enums import DeliveryStatus, RunStatus
from comparisons.services.delivery import DossierDeliveryService
from delivery.base import MailTransportError, OutboundMessage
from mailboxes.services.linking import MailboxLinkingService
from tests.conftest import RecordingTransport

pytestmark = pytest.mark.django_db

COLLECTION = "/api/v1/comparisons"


def service(transport) -> DossierDeliveryService:
    return DossierDeliveryService(
        mailboxes=MailboxLinkingService(transport=transport)
    )


# --- the happy path ---------------------------------------------------------

def test_delivery_sends_from_the_customers_own_account(
    make_customer, make_mailbox, make_comparison, make_dossier, transport
):
    customer = make_customer()
    make_mailbox(customer, "customer-a@gmail.com")
    comparison = make_comparison(
        customer, status=RunStatus.COMPLETED, recipient_email="manager-a@example.com"
    )
    dossier = make_dossier(comparison)

    result = service(transport).deliver(customer, comparison.id)

    assert result["delivery_status"] == "sent"
    assert result["sender_email"] == "customer-a@gmail.com"
    assert result["recipient_email"] == "manager-a@example.com"

    sent = transport.sent[0]
    assert sent.sender == "customer-a@gmail.com"
    assert sent.recipient == "manager-a@example.com"
    assert "Northwind Analytics" in sent.subject

    dossier.refresh_from_db()
    assert dossier.delivery_status == DeliveryStatus.SENT
    assert dossier.delivered_from == "customer-a@gmail.com"
    assert dossier.provider_message_id == "msg-1"
    assert dossier.delivered_at is not None


def test_two_customers_send_from_their_own_accounts(
    make_customer, make_mailbox, make_comparison, make_dossier
):
    """A single shared sender does not meet the requirement.

    Two customers, two linked Gmail accounts, two recipients, one code path --
    and each message must leave FROM that customer's own address.
    """
    alice = make_customer("alice@example.com")
    bob = make_customer("bob@example.com")
    make_mailbox(alice, "customer-a@gmail.com")
    make_mailbox(bob, "customer-b@gmail.com")

    alice_run = make_comparison(
        alice, status=RunStatus.COMPLETED, recipient_email="manager-a@example.com"
    )
    bob_run = make_comparison(
        bob, status=RunStatus.COMPLETED,
        company_name="Globex", rival_one_name="Initech", rival_two_name="Umbrella",
        recipient_email="manager-b@example.com",
    )
    make_dossier(alice_run)
    make_dossier(bob_run)

    transport = RecordingTransport()
    deliverer = service(transport)

    alice_result = deliverer.deliver(alice, alice_run.id)
    bob_result = deliverer.deliver(bob, bob_run.id)

    assert alice_result["sender_email"] == "customer-a@gmail.com"
    assert bob_result["sender_email"] == "customer-b@gmail.com"
    assert alice_result["sender_email"] != bob_result["sender_email"]

    first, second = transport.sent
    assert (first.sender, first.recipient) == ("customer-a@gmail.com", "manager-a@example.com")
    assert (second.sender, second.recipient) == ("customer-b@gmail.com", "manager-b@example.com")

    # And the From header in the real MIME, not just our bookkeeping.
    assert first.as_mime()["From"] == "customer-a@gmail.com"
    assert second.as_mime()["From"] == "customer-b@gmail.com"


def test_the_pdf_is_attached(make_customer, make_mailbox, make_comparison,
                             make_dossier, transport):
    customer = make_customer()
    make_mailbox(customer)
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    make_dossier(comparison)

    service(transport).deliver(customer, comparison.id)

    attachments = transport.sent[0].attachments
    assert len(attachments) == 1
    assert attachments[0].filename.endswith(".pdf")
    assert attachments[0].data.startswith(b"%PDF")


def test_the_mime_carries_a_plain_text_alternative_and_the_html(
    make_customer, make_mailbox, make_comparison, make_dossier, transport
):
    customer = make_customer()
    make_mailbox(customer)
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    make_dossier(comparison)

    service(transport).deliver(customer, comparison.id)
    raw = transport.sent[0].as_mime().as_string()

    assert "text/plain" in raw
    assert "text/html" in raw
    assert "application/pdf" in raw
    assert "did not render it" in raw


# --- refusals, each naming its true reason ----------------------------------

def test_delivering_an_unfinished_run_is_refused(
    make_customer, make_mailbox, make_comparison, transport
):
    customer = make_customer()
    make_mailbox(customer)
    comparison = make_comparison(customer, status=RunStatus.RUNNING)

    from foundation.errors import Conflict

    with pytest.raises(Conflict) as exc:
        service(transport).deliver(customer, comparison.id)
    assert exc.value.code == "RUN_NOT_COMPLETED"
    assert transport.sent == []


def test_delivering_without_a_linked_mailbox_is_refused(
    make_customer, make_comparison, make_dossier, transport
):
    from foundation.errors import Conflict

    customer = make_customer()
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    dossier = make_dossier(comparison)

    with pytest.raises(Conflict) as exc:
        service(transport).deliver(customer, comparison.id)
    assert exc.value.code == "MAILBOX_NOT_CONNECTED"

    # Nothing was marked `sending`: the refusal happened before the attempt.
    dossier.refresh_from_db()
    assert dossier.delivery_status == DeliveryStatus.NOT_SENT


def test_a_recipient_equal_to_the_sender_is_refused(
    make_customer, make_mailbox, make_comparison, make_dossier, transport
):
    """The destination must be separate from the connected sending account."""
    from foundation.errors import Unprocessable

    customer = make_customer()
    make_mailbox(customer, "same@gmail.com")
    comparison = make_comparison(
        customer, status=RunStatus.COMPLETED, recipient_email="same@gmail.com"
    )
    make_dossier(comparison)

    with pytest.raises(Unprocessable) as exc:
        service(transport).deliver(customer, comparison.id)
    assert exc.value.code == "RECIPIENT_SAME_AS_SENDER"
    assert transport.sent == []


def test_a_run_with_no_dossier_is_refused(make_customer, make_mailbox,
                                          make_comparison, transport):
    from foundation.errors import NotFound

    customer = make_customer()
    make_mailbox(customer)
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    with pytest.raises(NotFound) as exc:
        service(transport).deliver(customer, comparison.id)
    assert exc.value.code == "DOSSIER_NOT_READY"


# --- failure is never reported as success -----------------------------------

def test_a_send_failure_is_recorded_and_the_run_stays_completed(
    make_customer, make_mailbox, make_comparison, make_dossier
):
    """Analysis completion and delivery are separate truths."""
    customer = make_customer()
    make_mailbox(customer)
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    dossier = make_dossier(comparison)

    transport = RecordingTransport(
        fail_with=MailTransportError("Gmail refused the message (400): bad recipient")
    )
    from foundation.errors import UpstreamFailed

    with pytest.raises(UpstreamFailed):
        service(transport).deliver(customer, comparison.id)

    dossier.refresh_from_db()
    assert dossier.delivery_status == DeliveryStatus.FAILED
    assert "Gmail refused" in dossier.delivery_error
    assert dossier.delivered_at is None
    assert dossier.provider_message_id == ""

    comparison.refresh_from_db()
    assert comparison.status == RunStatus.COMPLETED  # the report is still valid


def test_a_rejected_credential_asks_for_reconnection(
    make_customer, make_mailbox, make_comparison, make_dossier
):
    from foundation.errors import Conflict

    customer = make_customer()
    make_mailbox(customer)
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    make_dossier(comparison)

    transport = RecordingTransport(
        fail_with=MailTransportError("Gmail rejected the credential (401)",
                                     credential_rejected=True)
    )
    with pytest.raises(Conflict) as exc:
        service(transport).deliver(customer, comparison.id)
    assert exc.value.code == "MAILBOX_REAUTH_REQUIRED"


def test_delivery_still_succeeds_when_the_pdf_cannot_be_built(
    make_customer, make_mailbox, make_comparison, make_dossier, transport, monkeypatch
):
    """Losing an attachment beats not delivering at all -- and we say so."""
    from comparisons.rendering.print import ReportRenderError

    customer = make_customer()
    make_mailbox(customer)
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    dossier = make_dossier(comparison)

    monkeypatch.setattr(
        "comparisons.services.delivery.DossierPdfRenderer.render",
        lambda self: (_ for _ in ()).throw(ReportRenderError("font table unreadable")),
    )

    result = service(transport).deliver(customer, comparison.id)

    assert result["delivery_status"] == "sent"
    assert "PDF attachment skipped" in result["note"]
    assert transport.sent[0].attachments == []

    dossier.refresh_from_db()
    assert dossier.delivery_status == DeliveryStatus.SENT
    assert "PDF attachment skipped" in dossier.delivery_error


# --- through the endpoint ---------------------------------------------------

def test_the_deliver_endpoint_returns_no_credential(
    signed_in, make_mailbox, make_comparison, make_dossier, monkeypatch
):
    customer, client, _ = signed_in()
    make_mailbox(customer, "customer-a@gmail.com")
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    make_dossier(comparison)

    monkeypatch.setattr(
        "mailboxes.services.linking.MailboxLinkingService.transport",
        property(lambda self: RecordingTransport()),
    )

    response = client.post(f"{COLLECTION}/{comparison.id}/deliver")
    assert response.status_code == 200
    body = response.json()
    assert body["sender_email"] == "customer-a@gmail.com"

    rendered = str(body)
    for secret in ("access-token-plaintext", "refresh-token-plaintext", "Bearer"):
        assert secret not in rendered


def test_delivering_an_unfinished_run_through_the_endpoint_is_409(
    signed_in, make_mailbox, make_comparison
):
    customer, client, _ = signed_in()
    make_mailbox(customer)
    comparison = make_comparison(customer, status=RunStatus.QUEUED)
    response = client.post(f"{COLLECTION}/{comparison.id}/deliver")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "RUN_NOT_COMPLETED"


# --- the outbound message itself --------------------------------------------

def test_outbound_message_headers():
    message = OutboundMessage(
        sender="from@example.com", recipient="to@example.com",
        subject="Competitive analysis: Northwind", html_body="<p>hi</p>",
    ).as_mime()
    assert message["From"] == "from@example.com"
    assert message["To"] == "to@example.com"
    assert message["Subject"] == "Competitive analysis: Northwind"


def test_outbound_message_without_an_attachment_is_multipart_alternative():
    raw = OutboundMessage(
        sender="f@example.com", recipient="t@example.com",
        subject="s", html_body="<p>hi</p>",
    ).as_mime().as_string()
    assert "multipart/alternative" in raw
    assert "application/pdf" not in raw
