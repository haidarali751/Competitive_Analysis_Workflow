"""Keep credentials out of the log file.

Required, not optional: the inherited .env sets LOG_LEVEL=DEBUG, and httpx and
Django both log request detail at that level. A redaction pass on the way into
every handler is the only place that catches all of it at once.
"""
from __future__ import annotations

import logging
import re

_PATTERNS = [
    # Bearer <token>.
    #
    # This runs FIRST, and the order is load-bearing. `Authorization: Bearer x`
    # also matches the key/value rule below, whose value group stops at the
    # first space -- so that rule alone redacts the word "Bearer" and leaves the
    # token sitting in the log. Catching the token here first is the fix.
    re.compile(r"(?i)\b(bearer\s+)([A-Za-z0-9._~+/=-]{8,})"),
    # key = value / "key": "value" forms, for the names worth hiding
    re.compile(
        r"(?i)\b(access[_-]?token|refresh[_-]?token|client[_-]?secret|api[_-]?key"
        r"|authorization|x-callback-token|x-n8n-api-key|password"
        # Plain `token=` too. The specific names above are what the OAuth and
        # n8n payloads use, but a hand-written `logger.info(\"token=%s\", ...)`
        # is exactly the line that leaks one, and it matched none of them.
        # `\b` keeps this from splitting `access_token`: there is no word
        # boundary between the underscore and the `t`.
        r"|token|secret)"
        r"(\"?\s*[:=]\s*\"?)([^\s,&\"})]+)"
    ),
    # An OAuth authorization code. `code` cannot join the group above: this
    # project logs its own error codes as `code=MAILBOX_NOT_CONNECTED`, and
    # redacting those would destroy the single most useful field on the line
    # while protecting nothing. A Google authorization code always contains a
    # lowercase letter or a slash, which a SCREAMING_CASE error code never does,
    # so requiring one separates them without a list of exceptions to maintain.
    #
    # Deliberately NOT case-insensitive: `(?i)` would apply to the `[a-z/]`
    # lookahead too, making it match uppercase and defeating the whole
    # distinction. Lowercase `code` is what appears both in OAuth redirect URLs
    # and in our own log lines, so nothing is lost.
    re.compile(r"\b(code)(\"?\s*[:=]\s*\"?)((?=[^\s,&\"})]*[a-z/])[^\s,&\"})]{8,})"),
    # Known key shapes, wherever they appear
    re.compile(r"\b(AIza[0-9A-Za-z_-]{10,})"),
    re.compile(r"\b(AQ\.[0-9A-Za-z_-]{10,})"),
    re.compile(r"\b(GOCSPX-[0-9A-Za-z_-]{6,})"),
    re.compile(r"\b(tvly-[0-9A-Za-z_-]{6,})"),
    re.compile(r"\b(gh[pousr]_[0-9A-Za-z]{10,})"),
]

REDACTED = "[REDACTED]"


class CredentialRedactingFilter(logging.Filter):
    """Rewrite the formatted message in place; never drop the record.

    Dropping would hide the event entirely, which is worse than a redacted line:
    the point is to keep the signal and lose only the secret.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a broken format string is not our problem to raise here
            return True

        cleaned = self.scrub(message)
        if cleaned != message:
            record.msg = cleaned
            record.args = ()
        return True

    @staticmethod
    def scrub(text: str) -> str:
        for pattern in _PATTERNS:
            if pattern.groups >= 3:
                text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
            elif pattern.groups == 2:
                text = pattern.sub(lambda m: f"{m.group(1)}{REDACTED}", text)
            else:
                text = pattern.sub(REDACTED, text)
        return text
