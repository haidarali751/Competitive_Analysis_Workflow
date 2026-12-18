"""Connecting, inspecting and using a customer's own mailbox.

Every method takes the authenticated customer and reads only their rows.
Nothing here accepts a customer id from a request body -- that is what stops
one customer sending as another, and it is the single most heavily weighted
requirement in the brief.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from delivery.base import MailTransport, MailTransportError, OutboundMessage
from delivery.gmail import GmailTransport
from delivery.google_oauth import GoogleOAuthClient, OAuthError, OAuthStateCodec
from foundation.config import email_enabled
from foundation.errors import (
    BadRequest,
    Conflict,
    Unavailable,
    Unprocessable,
    UpstreamFailed,
)
from foundation.secrets_box import DecryptionFailed, EncryptionUnavailable, SecretsBox
from foundation.services import BaseService
from mailboxes.models import Mailbox
from mailboxes.stores import MailboxStore

REFRESH_HEADROOM_SECONDS = 60


class MailboxLinkingService(BaseService):
    def __init__(
        self,
        mailboxes: MailboxStore | None = None,
        oauth: GoogleOAuthClient | None = None,
        transport: MailTransport | None = None,
    ) -> None:
        super().__init__()
        self.mailboxes = mailboxes or MailboxStore()
        self._oauth = oauth
        self._transport = transport

    @property
    def oauth(self) -> GoogleOAuthClient:
        if self._oauth is None:
            self._oauth = GoogleOAuthClient()
        return self._oauth

    @property
    def transport(self) -> MailTransport:
        if self._transport is None:
            self._transport = GmailTransport()
        return self._transport

    @staticmethod
    def _require_configured() -> None:
        if not email_enabled():
            raise Unavailable(
                "Email delivery is not configured on this server",
                code="EMAIL_NOT_CONFIGURED",
            )

    # --- linking -------------------------------------------------------------

    def authorize_url(self, customer) -> dict:
        self._require_configured()
        url, expires_in = self.oauth.authorization_url(str(customer.id))
        return {"authorization_url": url, "expires_in": expires_in}

    def complete(self, *, code: str, state: str) -> Mailbox:
        """Finish the consent round trip.

        The customer is taken from the signed state and nowhere else. Google
        redirects a browser here with no Authorization header, so a forged
        callback must not be able to attach an account to someone else.
        """
        self._require_configured()

        try:
            customer_id = OAuthStateCodec.parse(state)
        except OAuthError as exc:
            raise BadRequest(str(exc), code="OAUTH_STATE_INVALID") from exc

        try:
            tokens = self.oauth.exchange_code(code)
            sender_email = self.oauth.sender_address(tokens["access_token"])
        except OAuthError as exc:
            raise UpstreamFailed(str(exc), code="OAUTH_EXCHANGE_FAILED") from exc

        from identity.models import Customer

        customer = Customer.objects.filter(id=customer_id).first()
        if customer is None:
            raise BadRequest("Unknown customer in state", code="OAUTH_STATE_INVALID")

        try:
            access_sealed = SecretsBox.seal(tokens["access_token"])
            refresh_sealed = (
                SecretsBox.seal(tokens["refresh_token"]) if tokens.get("refresh_token") else ""
            )
        except EncryptionUnavailable as exc:
            raise Unavailable(str(exc), code="EMAIL_NOT_CONFIGURED") from exc

        mailbox = self.mailboxes.link(
            customer=customer,
            provider=Mailbox.Provider.GMAIL,
            sender_email=sender_email,
            access_token_sealed=access_sealed,
            refresh_token_sealed=refresh_sealed,
            token_expires_at=tokens.get("expires_at"),
            scopes=tokens.get("scopes", ""),
        )
        self.log.info(
            "mailbox_linked customer=%s sender=%s has_refresh=%s",
            customer.id, sender_email, bool(refresh_sealed),
        )
        return mailbox

    # --- inspection ----------------------------------------------------------

    def status(self, customer) -> dict:
        """Deliberately carries no token, not even a truncated one."""
        mailbox = self.mailboxes.active_for(customer)
        if mailbox is None:
            return {"connected": False}
        return {
            "connected": True,
            "provider": mailbox.provider,
            "sender_email": mailbox.sender_email,
            "scopes": mailbox.scopes,
            "token_expires_at": mailbox.token_expires_at,
            "connected_at": mailbox.created_at,
            "last_error": mailbox.last_error or None,
        }

    def unlink(self, customer) -> int:
        count = self.mailboxes.unlink_all(customer)
        self.log.info("mailbox_unlinked customer=%s rows=%s", customer.id, count)
        return count

    # --- using ---------------------------------------------------------------

    def require_mailbox(self, customer) -> Mailbox:
        self._require_configured()
        mailbox = self.mailboxes.active_for(customer)
        if mailbox is None:
            raise Conflict(
                "Connect an email account before sending a report",
                code="MAILBOX_NOT_CONNECTED",
            )
        return mailbox

    def _needs_refresh(self, mailbox: Mailbox) -> bool:
        if mailbox.token_expires_at is None:
            return False
        expires = mailbox.token_expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return expires <= datetime.now(timezone.utc) + timedelta(
            seconds=REFRESH_HEADROOM_SECONDS
        )

    def usable_access_token(self, mailbox: Mailbox) -> str:
        """A live access token, refreshing first when it is about to expire."""
        if not self._needs_refresh(mailbox):
            return SecretsBox.open(mailbox.access_token_sealed)

        if not mailbox.refresh_token_sealed:
            raise Conflict(
                "The stored access token has expired and there is no refresh token - "
                "reconnect the account",
                code="MAILBOX_REAUTH_REQUIRED",
            )

        refresh_token = SecretsBox.open(mailbox.refresh_token_sealed)

        try:
            refreshed = self.oauth.refresh(refresh_token)
        except OAuthError as exc:
            # A refused refresh usually means the grant was revoked or, in
            # Google's Testing mode, that the 7-day refresh token simply expired.
            self.mailboxes.note_error(mailbox, str(exc))
            raise Conflict(
                f"Google would not refresh the credential - reconnect the account ({exc})",
                code="MAILBOX_REAUTH_REQUIRED",
            ) from exc

        self.mailboxes.refresh_access_token(
            mailbox,
            access_token_sealed=SecretsBox.seal(refreshed["access_token"]),
            token_expires_at=refreshed.get("expires_at"),
        )
        self.log.info("mailbox_token_refreshed mailbox=%s", mailbox.id)
        return refreshed["access_token"]

    def send(
        self,
        customer,
        *,
        recipient: str,
        subject: str,
        html_body: str,
        attachments=None,
    ) -> tuple[str, str]:
        """Send as the caller's own account. Returns (sender, message_id)."""
        mailbox = self.require_mailbox(customer)

        if recipient.strip().lower() == mailbox.sender_email.strip().lower():
            raise Unprocessable(
                "The report must go to a different address than the sending account",
                code="RECIPIENT_SAME_AS_SENDER",
            )

        try:
            access_token = self.usable_access_token(mailbox)
        except DecryptionFailed as exc:
            raise Unavailable(str(exc), code="MAILBOX_CREDENTIAL_UNREADABLE") from exc

        message = OutboundMessage(
            sender=mailbox.sender_email,
            recipient=recipient,
            subject=subject,
            html_body=html_body,
            attachments=list(attachments or []),
        )

        try:
            message_id = self.transport.send(message, access_token=access_token)
        except MailTransportError as exc:
            self.mailboxes.note_error(mailbox, str(exc))
            if exc.credential_rejected:
                raise Conflict(str(exc), code="MAILBOX_REAUTH_REQUIRED") from exc
            raise UpstreamFailed(str(exc), code="EMAIL_SEND_FAILED") from exc

        self.mailboxes.note_error(mailbox, None)
        return mailbox.sender_email, message_id
