"""The log redaction filter.

Worth testing properly for two reasons. It is the only thing standing between
`LOG_LEVEL=DEBUG` and a log file full of OAuth tokens -- and a redaction rule
that is slightly too greedy is its own kind of failure, because it destroys the
field you needed in order to debug the incident.

Both directions are asserted here: secrets must go, and everything else must
stay.
"""
from __future__ import annotations

import logging

import pytest

from foundation.logging_filters import REDACTED, CredentialRedactingFilter

scrub = CredentialRedactingFilter.scrub


# --- things that must be removed --------------------------------------------

@pytest.mark.parametrize("secret, line", [
    ("ya29.a0ARrdaM-notarealtoken", '{"access_token": "ya29.a0ARrdaM-notarealtoken"}'),
    ("1//09notarealrefreshtoken", '{"refresh_token":"1//09notarealrefreshtoken"}'),
    ("GOCSPX-notarealclientsecret", "client_secret=GOCSPX-notarealclientsecret"),
    ("AIzaSyNotARealGeminiKey00", "using key AIzaSyNotARealGeminiKey00 for gemini"),
    ("AQ.Ab8RN6NotARealKey000", "gemini AQ.Ab8RN6NotARealKey000 configured"),
    ("tvly-notarealtavilykey", "search provider tvly-notarealtavilykey"),
    ("ghp_notarealgithubtoken00", "remote ghp_notarealgithubtoken00"),
    ("0123456789abcdef0123456789", "x-callback-token: 0123456789abcdef0123456789"),
    ("notarealpassword123", "password=notarealpassword123"),
    ("eyJhbGciOiJIUzI1NiJ9.notareal", "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.notareal"),
    ("4/0AX4XfWh-notarealauthcode", "callback code=4/0AX4XfWh-notarealauthcode"),
    ("0Ab-cDeFgHiJkLmNoPqRs", "GET /oauth/return?code=4/0Ab-cDeFgHiJkLmNoPqRs&state=x"),
])
def test_a_credential_never_survives(secret, line):
    cleaned = scrub(line)
    assert secret not in cleaned, f"{secret!r} survived in {cleaned!r}"
    assert REDACTED in cleaned


def test_a_bearer_token_is_caught_even_though_authorization_also_matches():
    """Ordering regression.

    `Authorization: Bearer <token>` matches the key/value rule too, and that
    rule's value group stops at the first space -- so on its own it redacts the
    word "Bearer" and leaves the token in the log. The Bearer rule therefore has
    to run first. This is the test that pins that order down.
    """
    cleaned = scrub("Authorization: Bearer H4sIAEP2JGsC4WQ3XKDIBCFn6gdwJiZXqZq")
    assert "H4sIAEP2JGsC" not in cleaned


def test_a_token_in_a_query_string_is_caught():
    cleaned = scrub("GET https://example.test/x?api_key=notarealkey12345&page=2")
    assert "notarealkey12345" not in cleaned
    assert "page=2" in cleaned   # the rest of the URL is still readable


# --- things that must be kept -----------------------------------------------

@pytest.mark.parametrize("code", [
    "CALLBACK_UNAUTHENTICATED",
    "MAILBOX_NOT_CONNECTED",
    "RECIPIENT_SAME_AS_SENDER",
    "NOT_FOUND",
    "UPSTREAM_FAILED",
])
def test_our_own_error_codes_are_not_mistaken_for_oauth_codes(code):
    """`code=` appears in OAuth redirects and in our own error logs.

    Redacting the latter would blank out the most useful field on the line while
    protecting nothing at all. The rule tells them apart by requiring a
    lowercase letter or a slash, which a SCREAMING_CASE error code never has.
    """
    line = f"app_error code={code} status=401 rid=abc123"
    cleaned = scrub(line)
    assert code in cleaned, f"error code {code} was redacted: {cleaned!r}"
    assert cleaned == line


def test_an_ordinary_message_is_left_exactly_alone():
    line = "dispatch_ok run=7d29ce10 execution=18 status=200 elapsed=812ms"
    assert scrub(line) == line


def test_a_request_id_survives():
    """Request ids are how a user-visible failure gets traced. They must stay."""
    line = "app_error code=NOT_FOUND rid=dfc78d69c26442f7b755351e1083f160"
    cleaned = scrub(line)
    assert "dfc78d69c26442f7b755351e1083f160" in cleaned


# --- filter behaviour --------------------------------------------------------

def _record(message, *args):
    return logging.LogRecord("test", logging.INFO, __file__, 1, message, args, None)


def test_the_filter_rewrites_rather_than_dropping_the_record():
    """Dropping would hide the event, which is worse than a redacted line.

    The point is to keep the signal and lose only the secret.
    """
    record = _record("token=%s", "ya29.a0ARrdaM-notarealtoken")
    assert CredentialRedactingFilter().filter(record) is True
    assert "ya29.a0ARrdaM" not in record.getMessage()


def test_a_broken_format_string_does_not_raise_out_of_logging():
    """A logging filter must never be the thing that crashes a request.

    `record.getMessage()` interpolates, so a mismatched format string raises
    here rather than at the call site.
    """
    record = _record("two placeholders %s %s", "only-one")
    assert CredentialRedactingFilter().filter(record) is True


def test_a_clean_record_keeps_its_args_for_lazy_formatting():
    record = _record("plain %s", "value")
    CredentialRedactingFilter().filter(record)
    assert record.getMessage() == "plain value"
