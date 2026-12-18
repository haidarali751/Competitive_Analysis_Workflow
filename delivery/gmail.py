"""Sending through the Gmail API, as the customer who granted consent.

The access token arrives already decrypted and refreshed. This module does not
touch storage and does not log the token or the message body.
"""
from __future__ import annotations

import logging

import httpx
from django.conf import settings

from delivery.base import MailTransport, MailTransportError, OutboundMessage

logger = logging.getLogger(__name__)

SEND_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


class GmailTransport(MailTransport):
    name = "gmail_oauth"

    def __init__(self, timeout: int | None = None) -> None:
        self.timeout = timeout or settings.EMAIL_TIMEOUT_SECONDS

    def send(self, message: OutboundMessage, *, access_token: str) -> str:
        try:
            response = httpx.post(
                SEND_ENDPOINT,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                json={"raw": message.as_base64url()},
                timeout=self.timeout,
            )
        except httpx.HTTPError as exc:
            raise MailTransportError(f"Could not reach Gmail: {exc}") from exc

        if response.status_code in (401, 403):
            raise MailTransportError(
                f"Gmail rejected the credential ({response.status_code}) - "
                "the customer needs to reconnect their account",
                credential_rejected=True,
            )

        if response.status_code != 200:
            raise MailTransportError(
                f"Gmail refused the message ({response.status_code}): {response.text[:300]}"
            )

        try:
            message_id = (response.json() or {}).get("id")
        except ValueError:
            message_id = None

        if not message_id:
            raise MailTransportError("Gmail accepted the request but returned no message id")

        logger.info("gmail_send_ok message_id=%s", message_id)
        return message_id
