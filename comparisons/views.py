"""Comparison endpoints.

The three dossier renderers are plain synchronous views on purpose: a PDF takes
a few hundred milliseconds, and Django's WSGI worker pool is where that belongs.
"""
from __future__ import annotations

from django.http import HttpResponse
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from comparisons.naming import filename_stem, subtitle_for
from comparisons.presenters import ComparisonPresenter
from comparisons.rendering.print import DossierPdfRenderer, ReportRenderError
from comparisons.rendering.web import StandalonePageRenderer
from comparisons.serializers import (
    ComparisonSerializer,
    DeliveryResultSerializer,
    DossierSerializer,
    SubmitComparisonSerializer,
)
from comparisons.services.delivery import DossierDeliveryService
from comparisons.services.submission import SubmissionService
from foundation.errors import AppError


class _CustomerView(APIView):
    permission_classes = [IsAuthenticated]

    @property
    def submissions(self) -> SubmissionService:
        return SubmissionService()


class ComparisonCollectionView(_CustomerView):
    """POST /api/v1/comparisons  -  GET /api/v1/comparisons"""

    def post(self, request):
        serializer = SubmitComparisonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        created = self.submissions.submit(request.user, serializer.validated_data)
        return Response(
            ComparisonSerializer(created).data, status=status.HTTP_201_CREATED
        )

    def get(self, request):
        return Response(self.submissions.list_for(request.user), status=status.HTTP_200_OK)


class ComparisonDetailView(_CustomerView):
    """GET /api/v1/comparisons/{id}"""

    def get(self, request, comparison_id):
        payload = self.submissions.detail(request.user, comparison_id)
        return Response(ComparisonSerializer(payload).data, status=status.HTTP_200_OK)


class DossierJsonView(_CustomerView):
    """GET /api/v1/comparisons/{id}/dossier  -  the structured JSON."""

    def get(self, request, comparison_id):
        payload = self.submissions.dossier(request.user, comparison_id)
        return Response(DossierSerializer(payload).data, status=status.HTTP_200_OK)


class _RenderedDossierView(_CustomerView):
    """Shared lookup for the two rendered formats.

    Reuses the service's scoped lookup, so a foreign id is 404 here exactly as
    it is on the JSON route and the three cannot drift apart on authorisation.
    """

    def _context(self, request, comparison_id) -> dict:
        comparison, dossier = self.submissions._own_with_dossier_or_404(
            request.user, comparison_id
        )
        return {
            "payload": dossier.payload,
            "sources": dossier.sources or [],
            "title": comparison.company_name,
            "subtitle": subtitle_for(
                comparison.company_name, dossier.created_at, dossier.source_count
            ),
            "stem": filename_stem(comparison.company_name),
        }


class DossierPageView(_RenderedDossierView):
    """GET /api/v1/comparisons/{id}/dossier.html"""

    def get(self, request, comparison_id):
        ctx = self._context(request, comparison_id)
        html = StandalonePageRenderer(
            ctx["payload"], ctx["sources"],
            title=ctx["title"], subtitle=ctx["subtitle"], for_print=False,
        ).render()
        return HttpResponse(html, content_type="text/html; charset=utf-8")


class DossierPdfView(_RenderedDossierView):
    """GET /api/v1/comparisons/{id}/dossier.pdf  -  built on demand, not stored."""

    def get(self, request, comparison_id):
        ctx = self._context(request, comparison_id)
        try:
            pdf = DossierPdfRenderer(
                ctx["payload"], ctx["sources"],
                title=ctx["title"], subtitle=ctx["subtitle"],
            ).render()
        except ReportRenderError as exc:
            raise AppError(str(exc), code="DOSSIER_RENDER_FAILED", status_code=500)

        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{ctx["stem"]}.pdf"'
        return response


class DispatchView(_CustomerView):
    """POST /api/v1/comparisons/{id}/dispatch  -  re-run a failed analysis."""

    def post(self, request, comparison_id):
        payload = self.submissions.redispatch(request.user, comparison_id)
        return Response(ComparisonSerializer(payload).data, status=status.HTTP_200_OK)


class DeliverView(_CustomerView):
    """POST /api/v1/comparisons/{id}/deliver

    Delivery is explicit rather than automatic on completion, so a bounced
    email never looks like a failed analysis and can be retried on its own.
    """

    def post(self, request, comparison_id):
        result = DossierDeliveryService().deliver(request.user, comparison_id)
        return Response(
            DeliveryResultSerializer(result).data, status=status.HTTP_200_OK
        )
