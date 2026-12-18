"""Shared fixtures.

Everything here is hermetic: no network, no Gmail, no model provider. Where an
outbound call would happen, the test substitutes a fake through the same seam
production uses (a store, a transport, an OAuth client), so what is exercised
is the real wiring and only the far end is replaced.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from comparisons.enums import RunStatus
from comparisons.models import Comparison, Dossier
from delivery.base import MailTransport
from foundation.secrets_box import SecretsBox
from identity.models import Customer
from identity.passwords import hasher
from mailboxes.models import Mailbox


@pytest.fixture(autouse=True)
def _reset_cipher():
    SecretsBox.reset_cache()
    yield
    SecretsBox.reset_cache()


@pytest.fixture
def api() -> APIClient:
    return APIClient()


@pytest.fixture
def make_customer(db):
    def _make(email: str | None = None, password: str = "correct-horse-battery") -> Customer:
        return Customer.objects.create_customer(
            email=email or f"c-{uuid.uuid4().hex[:8]}@example.com",
            password_hash=hasher.hash(password),
            company_name="Acme Ltd",
        )
    return _make


@pytest.fixture
def signed_in(api, make_customer):
    """A (customer, authorised client) pair. Tokens are minted the real way."""
    from identity.services.sessions import SessionService

    def _make(email: str | None = None):
        customer = make_customer(email)
        tokens = SessionService().issue_pair(customer)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access_token']}")
        return customer, client, tokens
    return _make


@pytest.fixture
def submission_payload():
    def _make(**overrides) -> dict:
        base = {
            "company_name": "Northwind Analytics",
            "company_website": "https://northwind.example.com",
            "rival_one_name": "Contoso Insights",
            "rival_one_website": "https://contoso.example.com",
            "rival_two_name": "Fabrikam Metrics",
            "rival_two_website": "https://fabrikam.example.com",
            "recipient_email": "manager@example.com",
            "priorities": [],
        }
        base.update(overrides)
        return base
    return _make


@pytest.fixture
def make_comparison(db, make_customer):
    def _make(customer=None, *, status=RunStatus.QUEUED, **overrides) -> Comparison:
        customer = customer or make_customer()
        fields = {
            "company_name": "Northwind Analytics",
            "company_website": "https://northwind.example.com",
            "rival_one_name": "Contoso Insights",
            "rival_one_website": "https://contoso.example.com",
            "rival_two_name": "Fabrikam Metrics",
            "rival_two_website": "https://fabrikam.example.com",
            "recipient_email": "manager@example.com",
            "priorities": [],
            "status": status,
        }
        fields.update(overrides)
        return Comparison.objects.create(customer=customer, **fields)
    return _make


def claim(value: str, support: str = "sourced", urls=None) -> dict:
    return {"value": value, "support": support, "source_urls": list(urls or [])}


SOURCE_URLS = [
    "https://northwind.example.com/pricing",
    "https://contoso.example.com/features",
    "https://fabrikam.example.com/about",
]


@pytest.fixture
def valid_report():
    """A dossier payload that passes DossierValidator.problem()."""
    def _make(**overrides) -> dict:
        entry = lambda name, role: {   # noqa: E731
            "name": name,
            "role": role,
            "profile": claim(f"{name} sells analytics", "sourced", SOURCE_URLS[:1]),
            "target_customer": claim("Mid-market retail", "inferred"),
            "key_features": [claim("Dashboards", "sourced", SOURCE_URLS[1:2])],
            "pricing": claim("\u20b9299/month", "sourced", SOURCE_URLS[:1]),
            "positioning": claim("Affordable analytics", "inferred"),
            "go_to_market": claim("Self-serve plus partners", "not_found"),
            "strengths": ["Fast onboarding"],
            "weaknesses": ["Thin integrations"],
        }
        payload = {
            "executive_summary": "Northwind leads on price but trails on integrations.",
            "company_overview": "Northwind Analytics is a mid-market analytics vendor.",
            "competitor_analysis": "Contoso targets enterprise; Fabrikam targets SMB.",
            "market_positioning": "Northwind sits between the two on price.",
            "key_differentiators": "Transparent pricing and a published API.",
            "strengths_weaknesses": "Strong onboarding, weak integration catalogue.",
            "opportunities_threats": "Opportunity in retail; threat from Contoso's move down-market.",
            "recommendations": "1. Publish an integration roadmap. 2. Target retail.",
            "comparison": [
                entry("Northwind Analytics", "customer"),
                entry("Contoso Insights", "competitor"),
                entry("Fabrikam Metrics", "competitor"),
            ],
        }
        payload.update(overrides)
        return payload
    return _make


@pytest.fixture
def report_sources():
    return [{"url": u, "title": f"Page {i}", "retrieved_at": "2026-12-18T00:00:00Z"}
            for i, u in enumerate(SOURCE_URLS, start=1)]


@pytest.fixture
def make_dossier(db, valid_report, report_sources):
    def _make(comparison, **overrides) -> Dossier:
        fields = {"payload": valid_report(), "sources": report_sources, "body_html": ""}
        fields.update(overrides)
        return Dossier.objects.create(comparison=comparison, **fields)
    return _make


@pytest.fixture
def make_mailbox(db):
    def _make(customer, sender_email="sender@example.com", *, refresh=True, expires_in=3600):
        return Mailbox.objects.create(
            customer=customer,
            provider=Mailbox.Provider.GMAIL,
            sender_email=sender_email,
            access_token_sealed=SecretsBox.seal("access-token-plaintext"),
            refresh_token_sealed=SecretsBox.seal("refresh-token-plaintext") if refresh else "",
            token_expires_at=(
                timezone.now() + timedelta(seconds=expires_in) if expires_in is not None else None
            ),
            scopes="openid email https://www.googleapis.com/auth/gmail.send",
        )
    return _make


class RecordingTransport(MailTransport):
    """Captures what would have been sent, instead of sending it."""

    name = "recording"

    def __init__(self, *, fail_with: Exception | None = None, message_id: str = "msg-1"):
        self.sent: list = []
        self.tokens: list[str] = []
        self.fail_with = fail_with
        self.message_id = message_id

    def send(self, message, *, access_token: str) -> str:
        if self.fail_with:
            raise self.fail_with
        self.sent.append(message)
        self.tokens.append(access_token)
        return self.message_id


@pytest.fixture
def transport():
    return RecordingTransport()
