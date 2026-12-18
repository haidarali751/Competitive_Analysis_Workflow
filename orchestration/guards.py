"""Authenticating n8n's callback.

The hook stores a report and moves a run to a final state, so it is an
authenticated write, not a public endpoint. Two credentials are accepted and
either is sufficient:

  X-Callback-Token  a shared secret n8n presents via a Header Auth credential.
                    Weaker -- it proves the caller knows the secret, not that
                    the body is untouched -- but it is what n8n can actually
                    send: a Code node has no crypto module, so it cannot HMAC
                    its own outgoing body, while a Header Auth credential needs
                    no code at all.

  X-Signature       HMAC-SHA256 over the exact raw body. Stronger, kept as a
                    first-class path for any caller that can compute it, and
                    required unconditionally by the sweep endpoint.

Both fail closed: an unconfigured secret refuses every caller. Treating "unset"
as "allow anyone" would turn a forgotten environment variable into an open
write endpoint.
"""
from __future__ import annotations

import hashlib
import hmac

from django.conf import settings


class HookAuthenticator:
    @staticmethod
    def sign(raw_body: bytes) -> str:
        secret = (settings.N8N_CALLBACK_SECRET or "").encode()
        if not secret:
            raise ValueError("N8N_CALLBACK_SECRET is not configured")
        return hmac.new(secret, raw_body, hashlib.sha256).hexdigest()

    @classmethod
    def signature_ok(cls, raw_body: bytes, provided: str | None) -> bool:
        if not provided or not provided.strip():
            return False
        try:
            expected = cls.sign(raw_body)
        except ValueError:
            return False
        return hmac.compare_digest(expected, provided.strip())

    @staticmethod
    def token_ok(provided: str | None) -> bool:
        if not provided or not provided.strip():
            return False
        expected = (settings.N8N_CALLBACK_TOKEN or "").strip()
        if not expected:
            return False
        return hmac.compare_digest(expected, provided.strip())

    @classmethod
    def accepts(cls, raw_body: bytes, *, token: str | None, signature: str | None) -> bool:
        """Either credential is enough for the result hook."""
        return cls.token_ok(token) or cls.signature_ok(raw_body, signature)
