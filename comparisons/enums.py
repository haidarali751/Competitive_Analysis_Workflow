from __future__ import annotations

from django.db import models


class RunStatus(models.TextChoices):
    """Where the analysis itself got to. Says nothing about email."""

    QUEUED = "queued", "Queued"
    RUNNING = "running", "Running"
    COMPLETED = "completed", "Completed"
    FAILED = "failed", "Failed"


class DeliveryStatus(models.TextChoices):
    """Where the *email* got to. Deliberately a separate column on a separate
    table, so "analysis completed, email failed" is representable in the schema
    rather than patched together in the API layer."""

    NOT_SENT = "not_sent", "Not sent"
    SENDING = "sending", "Sending"
    SENT = "sent", "Sent"
    FAILED = "failed", "Failed"


class Priority(models.TextChoices):
    """A closed vocabulary, not free text.

    The brief names pricing, features, positioning and target customers;
    go_to_market is added because the comparison table already renders that row,
    so leaving it out would be arbitrary. These values are interpolated into a
    search query and a model prompt, so nothing a customer types may reach
    either as prose.
    """

    PRICING = "pricing", "Pricing and packaging"
    FEATURES = "features", "Products, services and key features"
    POSITIONING = "positioning", "Market positioning and value proposition"
    TARGET_CUSTOMERS = "target_customers", "Target customers and industries"
    GO_TO_MARKET = "go_to_market", "Marketing and go-to-market approach"


MAX_PRIORITIES = 5

# The eight prose sections every dossier must carry, in render order.
REQUIRED_SECTIONS = (
    "executive_summary",
    "company_overview",
    "competitor_analysis",
    "market_positioning",
    "key_differentiators",
    "strengths_weaknesses",
    "opportunities_threats",
    "recommendations",
)

# Fields of a comparison entry that must be a {value, support, source_urls} claim.
CLAIM_FIELDS = ("profile", "target_customer", "pricing", "positioning", "go_to_market")

SUPPORT_LEVELS = ("sourced", "inferred", "not_found")
