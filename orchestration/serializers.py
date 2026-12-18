from __future__ import annotations

from rest_framework import serializers

from comparisons.enums import RunStatus


class WorkflowReportSerializer(serializers.Serializer):
    # The dossier body itself is validated by DossierValidator, not here: DRF
    # would only tell us it is a dict, and we need to say exactly which section
    # is missing so the failure message is worth reading.
    payload = serializers.DictField(required=False, allow_null=True)
    sources = serializers.ListField(required=False, allow_null=True, default=list)


class WorkflowResultSerializer(serializers.Serializer):
    """The body n8n posts back. Note what is absent: no customer id, no
    recipient, no credential. The workflow is never told whose run this is."""

    run_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=[RunStatus.COMPLETED, RunStatus.FAILED])
    report = WorkflowReportSerializer(required=False, allow_null=True)
    error = serializers.CharField(required=False, allow_null=True, allow_blank=True,
                                  max_length=4000)

    def validate(self, attrs):
        if attrs["status"] == RunStatus.COMPLETED and not attrs.get("report"):
            raise serializers.ValidationError(
                "A completed result must carry a report."
            )
        return attrs
