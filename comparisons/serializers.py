from __future__ import annotations

from rest_framework import serializers

from comparisons.enums import MAX_PRIORITIES, Priority


class PrioritiesField(serializers.ListField):
    """Normalise the focus list; reject what we cannot act on.

    Case and surrounding whitespace are forgiven and duplicates collapse,
    because those are typing accidents rather than requests. An unknown value is
    NOT forgiven: it would silently steer nothing, and a customer who asked for
    "price" deserves to be told we heard nothing rather than quietly ignored.
    """

    child = serializers.CharField(max_length=64)

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("allow_empty", True)
        kwargs.setdefault("default", list)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        raw = super().to_internal_value(data)
        allowed = set(Priority.values)
        cleaned: list[str] = []
        for item in raw:
            value = str(item).strip().lower()
            if not value:
                continue
            if value not in allowed:
                raise serializers.ValidationError(
                    f"'{value}' is not a known priority. "
                    f"Allowed: {', '.join(sorted(allowed))}"
                )
            if value not in cleaned:
                cleaned.append(value)
        if len(cleaned) > MAX_PRIORITIES:
            raise serializers.ValidationError(
                f"At most {MAX_PRIORITIES} priorities may be given, got {len(cleaned)}"
            )
        return cleaned


class SubmitComparisonSerializer(serializers.Serializer):
    """The analysis request. No customer_id field exists, by design -- identity
    comes from the bearer token and nothing in this body can influence it."""

    company_name = serializers.CharField(max_length=255, trim_whitespace=True)
    company_website = serializers.URLField(
        max_length=500, required=False, allow_blank=True, default=""
    )
    rival_one_name = serializers.CharField(max_length=255, trim_whitespace=True)
    rival_one_website = serializers.URLField(
        max_length=500, required=False, allow_blank=True, default=""
    )
    rival_two_name = serializers.CharField(max_length=255, trim_whitespace=True)
    rival_two_website = serializers.URLField(
        max_length=500, required=False, allow_blank=True, default=""
    )
    recipient_email = serializers.EmailField(max_length=320)
    priorities = PrioritiesField()

    def validate(self, attrs):
        names = [
            attrs["company_name"].strip().lower(),
            attrs["rival_one_name"].strip().lower(),
            attrs["rival_two_name"].strip().lower(),
        ]
        if len(set(names)) != 3:
            raise serializers.ValidationError(
                "The company and both competitors must be three different names."
            )
        return attrs


class DossierSummarySerializer(serializers.Serializer):
    id = serializers.CharField()
    delivery_status = serializers.CharField()
    delivered_at = serializers.DateTimeField(allow_null=True)
    source_count = serializers.IntegerField()
    created_at = serializers.DateTimeField()


class ComparisonSerializer(serializers.Serializer):
    """What a customer sees about their own run."""

    id = serializers.CharField()
    company_name = serializers.CharField()
    company_website = serializers.CharField(allow_blank=True)
    rival_one_name = serializers.CharField()
    rival_one_website = serializers.CharField(allow_blank=True)
    rival_two_name = serializers.CharField()
    rival_two_website = serializers.CharField(allow_blank=True)
    recipient_email = serializers.EmailField()
    priorities = serializers.ListField(child=serializers.CharField())
    status = serializers.CharField()
    # The n8n execution id is exposed on purpose: it is not a secret, and it is
    # what lets someone watching the demo match a row to a run on the canvas.
    execution_id = serializers.CharField(allow_blank=True)
    error_message = serializers.CharField(allow_blank=True)
    dossier = DossierSummarySerializer(allow_null=True)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()


class DossierSerializer(serializers.Serializer):
    id = serializers.CharField()
    comparison_id = serializers.CharField()
    payload = serializers.DictField()
    sources = serializers.ListField()
    delivery_status = serializers.CharField()
    delivery_error = serializers.CharField(allow_blank=True)
    delivered_at = serializers.DateTimeField(allow_null=True)
    delivered_from = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()


class DeliveryResultSerializer(serializers.Serializer):
    """Delivery outcome. Carries no credential of any kind."""

    comparison_id = serializers.CharField()
    delivery_status = serializers.CharField()
    sender_email = serializers.EmailField(allow_null=True)
    recipient_email = serializers.EmailField(allow_null=True)
    provider_message_id = serializers.CharField(allow_null=True)
    delivery_error = serializers.CharField(allow_null=True)
    note = serializers.CharField(allow_null=True, required=False)
