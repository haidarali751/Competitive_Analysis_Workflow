from __future__ import annotations

from django.db import IntegrityError, transaction

from foundation.errors import BadRequest, Conflict
from foundation.services import BaseService
from identity.passwords import hasher
from identity.services.sessions import SessionService
from identity.stores import CustomerStore


class SignupService(BaseService):
    def __init__(
        self,
        customers: CustomerStore | None = None,
        sessions: SessionService | None = None,
    ) -> None:
        super().__init__()
        self.customers = customers or CustomerStore()
        self.sessions = sessions or SessionService()

    @transaction.atomic
    def register(
        self,
        *,
        email: str,
        password: str,
        company_name: str = "",
        ip: str = "",
        user_agent: str = "",
    ) -> dict:
        weakness = hasher.validate_strength(password)
        if weakness:
            raise BadRequest(weakness, code="PASSWORD_TOO_WEAK")

        if self.customers.email_taken(email):
            raise Conflict("Email already registered", code="EMAIL_ALREADY_REGISTERED")

        try:
            customer = self.customers.register(
                email=email,
                password_hash=hasher.hash(password),
                company_name=company_name,
            )
        except IntegrityError as exc:
            # Two concurrent signups for one address: the unique index is the
            # real arbiter, the check above is only the friendly path.
            raise Conflict("Email already registered", code="EMAIL_ALREADY_REGISTERED") from exc

        self.log.info("customer_registered id=%s", customer.id)
        return self.sessions.issue_pair(customer, ip=ip, user_agent=user_agent)
