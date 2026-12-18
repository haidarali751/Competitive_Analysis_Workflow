"""What the backend tells n8n, and what it deliberately does not.

The envelope carries a run id, three company names and websites, the customer's
chosen priorities, and where to post the result. It carries NO customer id, NO
recipient address and NO credential of any kind.

That is not minimalism for its own sake. It means the exported workflow JSON is
safe to commit, a compromised n8n cannot address a customer's mailbox, and
ownership can only ever be resolved from our own database on the way back.
"""
from __future__ import annotations

from urllib.parse import urljoin

from django.conf import settings

CALLBACK_PATH = "/api/v1/hooks/workflow-result"


class TriggerEnvelopeBuilder:
    @staticmethod
    def callback_url() -> str:
        base = (settings.PUBLIC_API_BASE_URL or "").rstrip("/") + "/"
        return urljoin(base, CALLBACK_PATH.lstrip("/"))

    @classmethod
    def build(cls, comparison) -> dict:
        subjects = comparison.subjects()
        return {
            "run_id": str(comparison.id),
            "callback_url": cls.callback_url(),
            "subjects": [
                {
                    "name": s["name"],
                    "website": s["website"] or "",
                    "role": s["role"],
                }
                for s in subjects
            ],
            "priorities": list(comparison.priorities or []),
            "requested_at": comparison.created_at.isoformat() if comparison.created_at else None,
        }
