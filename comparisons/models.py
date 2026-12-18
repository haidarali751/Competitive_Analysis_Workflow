"""A comparison run and the dossier it produces.

Two tables, not one, because they have different lifetimes and different
truths: the run is the request and its status, the dossier is the artifact and
its delivery state. Keeping them apart is what makes "analysis completed, email
failed" a fact the schema can hold.
"""
from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models

from comparisons.enums import DeliveryStatus, Priority, RunStatus
from comparisons.managers import ComparisonManager


def _priorities_field():
    """A JSON list of Priority values, on every backend.

    A Postgres ArrayField would be the more native column, and it was the first
    choice -- but the field type is frozen into the migration file, so a
    migration generated against SQLite (which the hermetic test suite uses) and
    one generated against Postgres would disagree, and `makemigrations --check`
    would fail on whichever backend did not author it. One JSONField on both
    backends removes that whole class of drift.

    Nothing is lost: the value is a short list that is read whole and never
    filtered on, so a native text[] would buy an index we would never use.
    Validation of the members is in the serializer, where a bad value can be
    reported against the field the customer actually sent.
    """
    return models.JSONField(
        default=list,
        blank=True,
        help_text="Customer's chosen focus areas; empty list means no preference.",
    )


class Comparison(models.Model):
    """One submitted request: a company, two competitors, a recipient."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="comparisons",
        db_index=True,
    )

    company_name = models.CharField(max_length=255)
    company_website = models.URLField(max_length=500, blank=True, default="")
    rival_one_name = models.CharField(max_length=255)
    rival_one_website = models.URLField(max_length=500, blank=True, default="")
    rival_two_name = models.CharField(max_length=255)
    rival_two_website = models.URLField(max_length=500, blank=True, default="")

    # The destination for the report. Must differ from the connected sender,
    # which is checked at delivery time against the mailbox, not here.
    recipient_email = models.EmailField(max_length=320)

    priorities = _priorities_field()

    status = models.CharField(
        max_length=20, choices=RunStatus.choices, default=RunStatus.QUEUED, db_index=True
    )
    execution_id = models.CharField(
        max_length=100, blank=True, default="",
        help_text="n8n execution id, used by the reconciler to ask what happened.",
    )
    error_message = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ComparisonManager()

    class Meta:
        db_table = "comparison_run"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["customer", "-created_at"], name="ix_comparison_customer"),
            models.Index(fields=["status", "updated_at"], name="ix_comparison_sweep"),
        ]

    def __str__(self) -> str:
        return f"{self.company_name} vs {self.rival_one_name}/{self.rival_two_name}"

    @property
    def is_final(self) -> bool:
        return self.status in {RunStatus.COMPLETED, RunStatus.FAILED}

    def subjects(self) -> list[dict]:
        """The three companies, in the order the dossier must list them."""
        return [
            {"name": self.company_name, "website": self.company_website, "role": "customer"},
            {"name": self.rival_one_name, "website": self.rival_one_website, "role": "competitor"},
            {"name": self.rival_two_name, "website": self.rival_two_website, "role": "competitor"},
        ]


class Dossier(models.Model):
    """The produced report, one per comparison.

    `payload` is the structured JSON the brief asks for; the readable HTML and
    PDF are rendered from it on demand rather than stored, so a layout fix never
    requires re-running a paid research job.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    comparison = models.OneToOneField(
        Comparison, on_delete=models.CASCADE, related_name="dossier"
    )

    # JSONB on Postgres. The predecessor stored these as TEXT and json.loads'd
    # them at every read; a real JSON column makes them queryable and removes
    # the serialise/parse round trip.
    payload = models.JSONField()
    sources = models.JSONField(default=list, blank=True)
    body_html = models.TextField(blank=True, default="")

    delivery_status = models.CharField(
        max_length=20, choices=DeliveryStatus.choices, default=DeliveryStatus.NOT_SENT
    )
    delivery_error = models.TextField(blank=True, default="")
    delivered_at = models.DateTimeField(null=True, blank=True)
    delivered_from = models.EmailField(max_length=320, blank=True, default="")
    provider_message_id = models.CharField(max_length=255, blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "comparison_dossier"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"dossier for {self.comparison_id}"

    @property
    def source_count(self) -> int:
        return len(self.sources or [])
