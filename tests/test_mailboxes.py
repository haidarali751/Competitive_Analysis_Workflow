"""Linking a customer's own mailbox, and the guards around it."""
from __future__ import annotations

import time
from datetime import timedelta

import pytest
from django.utils import timezone

from delivery.google_oauth import (
    FORBIDDEN_SCOPES,
    GoogleOAuthClient,
    OAuthError,
    OAuthStateCodec,
)
from foundation.secrets_box import SecretsBox
from mailboxes.models import Mailbox
from mailboxes.services.linking import MailboxLinkingService

pytestmark = pytest.mark.django_db

AUTHORIZE = "/api/v1/mailboxes/authorize"
CURRENT = "/api/v1/mailboxes/current"
RETURN = "/api/v1/mailboxes/oauth/return"
LEGACY_RETURN = "/api/email/callback"


class FakeOAuth(GoogleOAuthClient):
    """Replaces only the network calls; the state codec stays real."""

    def __init__(self, *, email="sender@gmail.com", refresh_token="r1",
                 exchange_error=None, refresh_error=None, expires_in=3600):
        super().__init__()
        self.email = email
        self.refresh_token = refresh_token
        self.exchange_error = exchange_error
        self.refresh_error = refresh_error
        self.expires_in = expires_in
        self.refresh_calls = 0

    def exchange_code(self, code):
        if self.exchange_error:
            raise self.exchange_error
        return {
            "access_token": "at-1",
            "refresh_token": self.refresh_token,
            "expires_at": self._expiry_from(self.expires_in),
            "scopes": "openid email https://www.googleapis.com/auth/gmail.send",
        }

    def refresh(self, refresh_token):
        self.refresh_calls += 1
        if self.refresh_error:
            raise self.refresh_error
        return {"access_token": "at-2", "expires_at": self._expiry_from(3600),
                "scopes": "openid email"}

    def sender_address(self, access_token):
        return self.email


# --- the consent URL --------------------------------------------------------

def test_authorize_returns_a_google_consent_url(signed_in):
    _, client, _ = signed_in()
    response = client.get(AUTHORIZE)
    assert response.status_code == 200
    url = response.json()["authorization_url"]
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "access_type=offline" in url
    assert "prompt=consent" in url
    assert response.json()["expires_in"] > 0


def test_the_consent_url_asks_for_send_only(signed_in):
    """A leaked token must not be able to read a single message."""
    _, client, _ = signed_in()
    url = client.get(AUTHORIZE).json()["authorization_url"]

    assert "gmail.send" in url
    for forbidden in FORBIDDEN_SCOPES:
        assert forbidden.replace("/", "%2F").replace(":", "%3A") not in url
        assert forbidden not in url


def test_authorize_requires_authentication(api):
    assert api.get(AUTHORIZE).status_code == 401


def test_authorize_is_unavailable_when_email_is_not_configured(signed_in, settings):
    settings.GOOGLE_CLIENT_ID = ""
    _, client, _ = signed_in()
    response = client.get(AUTHORIZE)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "EMAIL_NOT_CONFIGURED"


# --- the signed state -------------------------------------------------------

def test_state_round_trips(make_customer):
    customer = make_customer()
    assert OAuthStateCodec.parse(OAuthStateCodec.issue(str(customer.id))) == str(customer.id)


def test_a_forged_state_is_refused(make_customer):
    customer = make_customer()
    state = OAuthStateCodec.issue(str(customer.id))
    payload, _, _signature = state.partition(".")
    with pytest.raises(OAuthError):
        OAuthStateCodec.parse(f"{payload}.{'0' * 64}")


def test_a_state_payload_cannot_be_swapped(make_customer):
    """Changing the customer id must break the MAC."""
    import base64

    alice = make_customer("alice@example.com")
    bob = make_customer("bob@example.com")
    state = OAuthStateCodec.issue(str(alice.id))
    encoded, _, signature = state.partition(".")
    decoded = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
    swapped = decoded.replace(str(alice.id), str(bob.id))
    reencoded = base64.urlsafe_b64encode(swapped.encode()).decode().rstrip("=")

    with pytest.raises(OAuthError):
        OAuthStateCodec.parse(f"{reencoded}.{signature}")


def test_an_expired_state_is_refused(make_customer, settings, monkeypatch):
    settings.EMAIL_OAUTH_STATE_TTL = 60
    customer = make_customer()
    state = OAuthStateCodec.issue(str(customer.id))
    monkeypatch.setattr(time, "time", lambda: time.time.__wrapped__() + 10_000
                        if hasattr(time.time, "__wrapped__") else 9_999_999_999)
    with pytest.raises(OAuthError):
        OAuthStateCodec.parse(state)


def test_the_oauth_return_refuses_a_forged_state(api, make_customer):
    customer = make_customer()
    state = OAuthStateCodec.issue(str(customer.id))
    bad = f"{state.partition('.')[0]}.{'f' * 64}"
    response = api.get(RETURN, {"code": "x", "state": bad})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "OAUTH_STATE_INVALID"
    assert Mailbox.objects.count() == 0


def test_the_oauth_return_reports_a_cancelled_consent(api):
    response = api.get(RETURN, {"error": "access_denied"})
    assert response.status_code == 400
    assert b"Connection cancelled" in response.content


# --- completing the link ----------------------------------------------------

def test_completing_the_link_stores_sealed_tokens(make_customer):
    customer = make_customer()
    oauth = FakeOAuth(email="customer-a@gmail.com")
    service = MailboxLinkingService(oauth=oauth)

    mailbox = service.complete(code="c", state=OAuthStateCodec.issue(str(customer.id)))

    assert mailbox.customer_id == customer.id
    assert mailbox.sender_email == "customer-a@gmail.com"
    # Ciphertext, not plaintext.
    assert "at-1" not in mailbox.access_token_sealed
    assert "r1" not in mailbox.refresh_token_sealed
    assert SecretsBox.open(mailbox.access_token_sealed) == "at-1"
    assert SecretsBox.open(mailbox.refresh_token_sealed) == "r1"


def test_the_sender_comes_from_google_not_from_the_caller(make_customer):
    """A customer cannot claim to send as someone else."""
    customer = make_customer()
    service = MailboxLinkingService(oauth=FakeOAuth(email="real-owner@gmail.com"))
    mailbox = service.complete(code="c", state=OAuthStateCodec.issue(str(customer.id)))
    assert mailbox.sender_email == "real-owner@gmail.com"


def test_reconnecting_updates_the_row_rather_than_duplicating(make_customer):
    customer = make_customer()
    service = MailboxLinkingService(oauth=FakeOAuth(email="same@gmail.com"))
    service.complete(code="c", state=OAuthStateCodec.issue(str(customer.id)))
    service.complete(code="c", state=OAuthStateCodec.issue(str(customer.id)))
    assert Mailbox.objects.filter(customer=customer).count() == 1


def test_a_reconsent_without_a_refresh_token_keeps_the_stored_one(make_customer):
    """Google omits refresh_token on a repeat grant it considers redundant."""
    customer = make_customer()
    MailboxLinkingService(oauth=FakeOAuth(refresh_token="original")).complete(
        code="c", state=OAuthStateCodec.issue(str(customer.id))
    )
    MailboxLinkingService(oauth=FakeOAuth(refresh_token=None)).complete(
        code="c", state=OAuthStateCodec.issue(str(customer.id))
    )
    mailbox = Mailbox.objects.get(customer=customer)
    assert SecretsBox.open(mailbox.refresh_token_sealed) == "original"


def test_a_refused_exchange_is_reported_as_upstream(make_customer):
    from foundation.errors import UpstreamFailed

    customer = make_customer()
    service = MailboxLinkingService(
        oauth=FakeOAuth(exchange_error=OAuthError("Token exchange failed (400)"))
    )
    with pytest.raises(UpstreamFailed):
        service.complete(code="c", state=OAuthStateCodec.issue(str(customer.id)))


# --- status and unlink ------------------------------------------------------

def test_status_reports_the_connection_without_leaking_a_token(signed_in, make_mailbox):
    customer, client, _ = signed_in()
    make_mailbox(customer, "sender@gmail.com")

    body = client.get(CURRENT).json()
    assert body["connected"] is True
    assert body["sender_email"] == "sender@gmail.com"

    rendered = str(body)
    assert "access-token-plaintext" not in rendered
    assert "refresh-token-plaintext" not in rendered
    assert "token" not in {k.lower() for k in body} - {"token_expires_at"}


def test_status_with_no_mailbox(signed_in):
    """The response shape is stable whether or not a mailbox is linked, so a
    client never has to branch on which keys exist."""
    _, client, _ = signed_in()
    body = client.get(CURRENT).json()
    assert body["connected"] is False
    assert body["sender_email"] is None
    assert body["provider"] is None


def test_unlink_deactivates(signed_in, make_mailbox):
    customer, client, _ = signed_in()
    mailbox = make_mailbox(customer)
    assert client.delete(CURRENT).status_code == 200
    mailbox.refresh_from_db()
    assert mailbox.is_active is False
    assert client.get(CURRENT).json()["connected"] is False


def test_unlink_when_nothing_is_connected_is_still_200(signed_in):
    _, client, _ = signed_in()
    response = client.delete(CURRENT)
    assert response.status_code == 200
    assert "No email account" in response.json()["message"]


# --- token refresh ----------------------------------------------------------

def test_a_live_token_is_used_without_refreshing(make_customer, make_mailbox):
    customer = make_customer()
    mailbox = make_mailbox(customer, expires_in=3600)
    oauth = FakeOAuth()
    token = MailboxLinkingService(oauth=oauth).usable_access_token(mailbox)
    assert token == "access-token-plaintext"
    assert oauth.refresh_calls == 0


def test_an_expiring_token_is_refreshed_first(make_customer, make_mailbox):
    """60 seconds of headroom, so a token never expires mid-send."""
    customer = make_customer()
    mailbox = make_mailbox(customer, expires_in=10)
    oauth = FakeOAuth()

    token = MailboxLinkingService(oauth=oauth).usable_access_token(mailbox)

    assert token == "at-2"
    assert oauth.refresh_calls == 1
    mailbox.refresh_from_db()
    assert SecretsBox.open(mailbox.access_token_sealed) == "at-2"


def test_an_expired_token_with_no_refresh_token_asks_for_reconnection(
    make_customer, make_mailbox
):
    from foundation.errors import Conflict

    customer = make_customer()
    mailbox = make_mailbox(customer, refresh=False, expires_in=-10)
    with pytest.raises(Conflict) as exc:
        MailboxLinkingService(oauth=FakeOAuth()).usable_access_token(mailbox)
    assert exc.value.code == "MAILBOX_REAUTH_REQUIRED"


def test_a_refused_refresh_asks_for_reconnection_and_records_why(
    make_customer, make_mailbox
):
    from foundation.errors import Conflict

    customer = make_customer()
    mailbox = make_mailbox(customer, expires_in=10)
    oauth = FakeOAuth(refresh_error=OAuthError("Token refresh failed (400): invalid_grant"))

    with pytest.raises(Conflict) as exc:
        MailboxLinkingService(oauth=oauth).usable_access_token(mailbox)

    assert exc.value.code == "MAILBOX_REAUTH_REQUIRED"
    mailbox.refresh_from_db()
    assert "invalid_grant" in mailbox.last_error


def test_a_token_expiry_in_the_past_triggers_a_refresh(make_customer, make_mailbox):
    customer = make_customer()
    mailbox = make_mailbox(customer, expires_in=None)
    mailbox.token_expires_at = timezone.now() - timedelta(hours=1)
    mailbox.save(update_fields=["token_expires_at"])
    oauth = FakeOAuth()
    MailboxLinkingService(oauth=oauth).usable_access_token(mailbox)
    assert oauth.refresh_calls == 1
