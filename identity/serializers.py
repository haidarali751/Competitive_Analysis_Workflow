from __future__ import annotations

from rest_framework import serializers

from identity.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH


class SignupSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=320)
    password = serializers.CharField(
        min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH, trim_whitespace=False
    )
    company_name = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )


class SigninSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=320)
    # No min_length: rejecting a short password here would answer "that is not
    # even the right shape", which is information the sign-in path must not give.
    password = serializers.CharField(max_length=MAX_PASSWORD_LENGTH, trim_whitespace=False)


class RefreshSerializer(serializers.Serializer):
    refresh_token = serializers.CharField(max_length=512, trim_whitespace=True)


class TokenPairSerializer(serializers.Serializer):
    access_token = serializers.CharField()
    refresh_token = serializers.CharField()
    token_type = serializers.CharField()
    expires_in = serializers.IntegerField()


class ProfileSerializer(serializers.Serializer):
    id = serializers.CharField()
    email = serializers.EmailField()
    company_name = serializers.CharField(allow_null=True)
    is_active = serializers.BooleanField()
    created_at = serializers.DateTimeField()
