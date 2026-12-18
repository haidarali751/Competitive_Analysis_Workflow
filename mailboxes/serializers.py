from __future__ import annotations

from rest_framework import serializers


class AuthorizeSerializer(serializers.Serializer):
    """Where to send the customer to grant consent."""

    authorization_url = serializers.CharField()
    expires_in = serializers.IntegerField()


class MailboxStatusSerializer(serializers.Serializer):
    """Deliberately carries no token, not even a truncated one."""

    connected = serializers.BooleanField()
    provider = serializers.CharField(required=False, allow_null=True)
    sender_email = serializers.EmailField(required=False, allow_null=True)
    scopes = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    token_expires_at = serializers.DateTimeField(required=False, allow_null=True)
    connected_at = serializers.DateTimeField(required=False, allow_null=True)
    last_error = serializers.CharField(required=False, allow_null=True)


class MessageSerializer(serializers.Serializer):
    message = serializers.CharField()
