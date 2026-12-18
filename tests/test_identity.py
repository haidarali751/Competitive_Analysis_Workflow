"""Signup, sign-in, rotation and the properties that protect them."""
from __future__ import annotations

import time

import pytest
from django.urls import reverse

from identity.models import Customer, SessionToken
from identity.services.sessions import SessionService
from identity.tokens import AccessTokenCodec

pytestmark = pytest.mark.django_db

SIGNUP = "/api/v1/identity/signup"
SIGNIN = "/api/v1/identity/signin"
REFRESH = "/api/v1/identity/session/refresh"
REVOKE = "/api/v1/identity/session/revoke"
PROFILE = "/api/v1/identity/profile"


def test_signup_returns_a_token_pair(api):
    response = api.post(SIGNUP, {"email": "a@example.com", "password": "hunter2hunter2"},
                        format="json")
    assert response.status_code == 201
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"] and body["refresh_token"]
    assert Customer.objects.filter(email="a@example.com").exists()


def test_signup_stores_a_hash_not_the_password(api):
    api.post(SIGNUP, {"email": "a@example.com", "password": "hunter2hunter2"}, format="json")
    customer = Customer.objects.get(email="a@example.com")
    assert "hunter2hunter2" not in customer.password_hash
    assert customer.password_hash.startswith("$argon2")


def test_signup_lowercases_the_address(api):
    api.post(SIGNUP, {"email": "MiXeD@Example.COM", "password": "hunter2hunter2"},
             format="json")
    assert Customer.objects.filter(email="mixed@example.com").exists()


def test_duplicate_signup_is_409(api):
    api.post(SIGNUP, {"email": "a@example.com", "password": "hunter2hunter2"}, format="json")
    response = api.post(SIGNUP, {"email": "a@example.com", "password": "other-password"},
                        format="json")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"


def test_weak_password_is_refused(api):
    response = api.post(SIGNUP, {"email": "a@example.com", "password": "x"}, format="json")
    assert response.status_code == 422  # serializer min_length fires first


def test_signin_succeeds_with_the_right_password(api, make_customer):
    make_customer("a@example.com", password="hunter2hunter2")
    response = api.post(SIGNIN, {"email": "a@example.com", "password": "hunter2hunter2"},
                        format="json")
    assert response.status_code == 200
    assert response.json()["access_token"]


def test_signin_enumeration_parity(api, make_customer):
    """An unknown address and a wrong password must be indistinguishable."""
    make_customer("known@example.com", password="hunter2hunter2")

    unknown = api.post(SIGNIN, {"email": "nobody@example.com", "password": "whatever-long"},
                       format="json")
    wrong = api.post(SIGNIN, {"email": "known@example.com", "password": "whatever-long"},
                     format="json")

    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json()["error"]["code"] == wrong.json()["error"]["code"]
    assert unknown.json()["error"]["message"] == wrong.json()["error"]["message"]


def test_lockout_after_repeated_failures(api, make_customer, settings):
    settings.AUTH_MAX_FAILED_SIGNINS = 3
    make_customer("a@example.com", password="hunter2hunter2")

    for _ in range(3):
        api.post(SIGNIN, {"email": "a@example.com", "password": "wrong-password"},
                 format="json")

    customer = Customer.objects.get(email="a@example.com")
    assert customer.locked_until is not None

    # Even the CORRECT password is refused while the lock holds.
    response = api.post(SIGNIN, {"email": "a@example.com", "password": "hunter2hunter2"},
                        format="json")
    assert response.status_code == 401


def test_profile_requires_a_token(api):
    assert api.get(PROFILE).status_code == 401


def test_profile_returns_the_caller(signed_in):
    customer, client, _ = signed_in("a@example.com")
    response = client.get(PROFILE)
    assert response.status_code == 200
    assert response.json()["email"] == "a@example.com"
    assert response.json()["id"] == str(customer.id)


def test_refresh_rotates_and_the_old_token_dies(api, signed_in):
    _, _, tokens = signed_in()
    first = api.post(REFRESH, {"refresh_token": tokens["refresh_token"]}, format="json")
    assert first.status_code == 200
    assert first.json()["refresh_token"] != tokens["refresh_token"]

    replay = api.post(REFRESH, {"refresh_token": tokens["refresh_token"]}, format="json")
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "SESSION_REUSE_DETECTED"


def test_reuse_revokes_the_whole_family_and_every_access_token(api, signed_in):
    customer, client, tokens = signed_in()
    assert client.get(PROFILE).status_code == 200

    rotated = api.post(REFRESH, {"refresh_token": tokens["refresh_token"]}, format="json")
    assert rotated.status_code == 200

    # Replay the spent token: the family burns.
    api.post(REFRESH, {"refresh_token": tokens["refresh_token"]}, format="json")

    # The access token minted before the bump is now dead too.
    assert client.get(PROFILE).status_code == 401

    live = SessionToken.objects.filter(customer=customer, revoked_at__isnull=True)
    assert live.count() == 0

    # And the token issued by the successful rotation cannot be spent either.
    after = api.post(REFRESH, {"refresh_token": rotated.json()["refresh_token"]},
                     format="json")
    assert after.status_code == 401


def test_revoke_is_idempotent_and_never_confirms_a_token(api, signed_in):
    _, _, tokens = signed_in()
    first = api.post(REVOKE, {"refresh_token": tokens["refresh_token"]}, format="json")
    second = api.post(REVOKE, {"refresh_token": "never-existed"}, format="json")
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()


def test_revoked_family_cannot_refresh(api, signed_in):
    _, _, tokens = signed_in()
    api.post(REVOKE, {"refresh_token": tokens["refresh_token"]}, format="json")
    response = api.post(REFRESH, {"refresh_token": tokens["refresh_token"]}, format="json")
    assert response.status_code == 401


def test_a_refresh_token_is_not_accepted_as_a_bearer(api, signed_in):
    """`typ` exists precisely to stop this."""
    _, _, tokens = signed_in()
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['refresh_token']}")
    assert api.get(PROFILE).status_code == 401


def test_tampered_token_is_rejected(api, signed_in):
    _, _, tokens = signed_in()
    mangled = tokens["access_token"][:-4] + "AAAA"
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {mangled}")
    assert api.get(PROFILE).status_code == 401


def test_expired_access_token_is_rejected(api, make_customer, settings):
    settings.AUTH_ACCESS_TOKEN_TTL = 60
    customer = make_customer()
    claims = AccessTokenCodec.claims_for(
        customer_id=str(customer.id), token_version=customer.token_version,
        family_id="00000000-0000-0000-0000-000000000000",
    )
    now = int(time.time())
    claims["iat"] = claims["nbf"] = now - 10_000
    claims["exp"] = now - 5_000
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessTokenCodec.encode(claims)}")
    assert api.get(PROFILE).status_code == 401


def test_token_for_an_inactive_customer_is_rejected(api, signed_in):
    customer, client, _ = signed_in()
    customer.is_active = False
    customer.save(update_fields=["is_active"])
    assert client.get(PROFILE).status_code == 401


def test_no_authorization_header_is_401_not_500(api):
    response = api.get(PROFILE)
    assert response.status_code == 401
    assert response.json()["error"]["code"] in {"UNAUTHORIZED", "TOKEN_INVALID"}


def test_every_response_carries_a_request_id(api):
    response = api.get(PROFILE)
    assert response["X-Request-ID"]
    assert response.json()["error"]["request_id"] == response["X-Request-ID"]
