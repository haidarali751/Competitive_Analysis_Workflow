"""The transport seam.

Gmail is the implementation the brief asks for, but it sits behind an abstract
MailTransport so the delivery service never imports Gmail directly. That is
what makes "swap in SMTP if Google's consent screen blocks us" a new class
rather than a rewrite -- and what lets the tests exercise delivery without a
network.
"""
from __future__ import annotations

import base64
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from email.message import EmailMessage


class MailTransportError(RuntimeError):
    """The message was not sent. Carries a reason fit to store and show."""

    def __init__(self, message: str, *, credential_rejected: bool = False) -> None:
        super().__init__(message)
        # Lets the caller tell "reconnect the account" apart from "try later".
        self.credential_rejected = credential_rejected


@dataclass
class Attachment:
    data: bytes
    filename: str
    maintype: str = "application"
    subtype: str = "pdf"


@dataclass
class OutboundMessage:
    sender: str
    recipient: str
    subject: str
    html_body: str
    attachments: list[Attachment] = field(default_factory=list)

    PLAIN_FALLBACK = (
        "This report is formatted as HTML. "
        "If you are reading this line, your mail client did not render it."
    )

    def as_mime(self) -> EmailMessage:
        """Build RFC 5322.

        A plain-text alternative goes first so a client that refuses HTML still
        shows something, and the HTML is attached as the richer alternative.
        Attachments go last; EmailMessage then restructures the whole thing into
        multipart/mixed itself, so no MIME is hand-assembled here.
        """
        message = EmailMessage()
        message["To"] = self.recipient
        message["From"] = self.sender
        message["Subject"] = self.subject
        message.set_content(self.PLAIN_FALLBACK)
        message.add_alternative(self.html_body, subtype="html")

        for attachment in self.attachments:
            message.add_attachment(
                attachment.data,
                maintype=attachment.maintype,
                subtype=attachment.subtype,
                filename=attachment.filename,
            )
        return message

    def as_base64url(self) -> str:
        return base64.urlsafe_b64encode(self.as_mime().as_bytes()).decode()


class MailTransport(ABC):
    """One method, because sending is the only thing a transport owes us."""

    name = "abstract"

    @abstractmethod
    def send(self, message: OutboundMessage, *, access_token: str) -> str:
        """Send and return the provider's message id, or raise MailTransportError."""
        raise NotImplementedError
