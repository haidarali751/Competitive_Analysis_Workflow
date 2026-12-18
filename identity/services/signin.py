from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from foundation.errors import Unauthorized
from foundation.services import BaseService
from identity.passwords import hasher
from identity.services.sessions import SessionService
from identity.stores import CustomerStore

# One message and one code for every sign-in failure. Saying "no such account"
# versus "wrong password" would turn this endpoint into a customer-list oracle.
_GENERIC = ("Invalid email or password", "INVALID_CREDENTIALS")


class SigninService(BaseService):
    def __init__(
        self,
        customers: CustomerStore | None = None,
        sessions: SessionService | None = None,
    ) -> None:
        super().__init__()
        self.customers = customers or CustomerStore()
        self.sessions = sessions or SessionService()

    def authenticate(
        self, *, email: str, password: str, ip: str = "", user_agent: str = ""
    ) -> dict:
        customer = self.customers.by_email(email)

        if customer is None:
            # Spend the same CPU as a real verify, then fail identically.
            hasher.dummy_verify(password)
            raise Unauthorized(_GENERIC[0], code=_GENERIC[1])

        if customer.is_locked():
            hasher.dummy_verify(password)
            raise Unauthorized(_GENERIC[0], code=_GENERIC[1])

        if not hasher.verify(customer.password_hash, password):
            self.customers.note_failed_signin(customer)
            if customer.failed_signin_count >= settings.AUTH_MAX_FAILED_SIGNINS:
                self.customers.lock_until(
                    customer,
                    timezone.now() + timedelta(minutes=settings.AUTH_LOCKOUT_MINUTES),
                )
                self.log.warning(
                    "account_locked customer=%s failures=%s",
                    customer.id, customer.failed_signin_count,
                )
            raise Unauthorized(_GENERIC[0], code=_GENERIC[1])

        if not customer.is_active:
            raise Unauthorized(_GENERIC[0], code=_GENERIC[1])

        # Upgrade the stored hash if our Argon2 parameters have moved on. The
        # plaintext is in hand exactly here and nowhere else, so this is the
        # only moment it can be done.
        if hasher.needs_rehash(customer.password_hash):
            self.customers.set_password_hash(customer, hasher.hash(password))

        self.customers.clear_signin_failures(customer)
        return self.sessions.issue_pair(customer, ip=ip, user_agent=user_agent)

    @staticmethod
    def profile(customer) -> dict:
        return {
            "id": str(customer.id),
            "email": customer.email,
            "company_name": customer.company_name or None,
            "is_active": customer.is_active,
            "created_at": customer.created_at,
        }
