"""Model instance -> plain dict, in one place.

A presenter rather than a ModelSerializer: the response shape is part of the
API contract and should not silently change because a column was added.
"""
from __future__ import annotations

from comparisons.models import Comparison, Dossier


class ComparisonPresenter:
    @staticmethod
    def dossier_summary(dossier: Dossier | None) -> dict | None:
        if dossier is None:
            return None
        return {
            "id": str(dossier.id),
            "delivery_status": dossier.delivery_status,
            "delivered_at": dossier.delivered_at,
            "source_count": dossier.source_count,
            "created_at": dossier.created_at,
        }

    @classmethod
    def one(cls, comparison: Comparison) -> dict:
        dossier = getattr(comparison, "dossier", None)
        return {
            "id": str(comparison.id),
            "company_name": comparison.company_name,
            "company_website": comparison.company_website,
            "rival_one_name": comparison.rival_one_name,
            "rival_one_website": comparison.rival_one_website,
            "rival_two_name": comparison.rival_two_name,
            "rival_two_website": comparison.rival_two_website,
            "recipient_email": comparison.recipient_email,
            "priorities": list(comparison.priorities or []),
            "status": comparison.status,
            "execution_id": comparison.execution_id,
            "error_message": comparison.error_message,
            "dossier": cls.dossier_summary(dossier),
            "created_at": comparison.created_at,
            "updated_at": comparison.updated_at,
        }

    @classmethod
    def many(cls, comparisons) -> dict:
        items = [cls.one(c) for c in comparisons]
        return {"comparisons": items, "total": len(items)}


class DossierPresenter:
    @staticmethod
    def full(dossier: Dossier) -> dict:
        return {
            "id": str(dossier.id),
            "comparison_id": str(dossier.comparison_id),
            "payload": dossier.payload,
            "sources": dossier.sources or [],
            "delivery_status": dossier.delivery_status,
            "delivery_error": dossier.delivery_error,
            "delivered_at": dossier.delivered_at,
            "delivered_from": dossier.delivered_from,
            "created_at": dossier.created_at,
        }
