"""Explicit paths, not a DRF router.

Two of these end in a dot -- dossier.html and dossier.pdf -- and a
DefaultRouter would treat that as a format suffix and mangle both. Writing them
out also keeps the URL table readable as the API's contract.
"""
from django.urls import path

from comparisons.views import (
    ComparisonCollectionView,
    ComparisonDetailView,
    DeliverView,
    DispatchView,
    DossierJsonView,
    DossierPageView,
    DossierPdfView,
)

app_name = "comparisons"

urlpatterns = [
    # Declared with the resource name included, so the collection route can be
    # "/api/v1/comparisons" with no trailing slash and the detail routes can
    # hang off it -- one include, one namespace.
    path("comparisons", ComparisonCollectionView.as_view(), name="collection"),
    path("comparisons/<uuid:comparison_id>", ComparisonDetailView.as_view(), name="detail"),
    path("comparisons/<uuid:comparison_id>/dossier", DossierJsonView.as_view(), name="dossier"),
    path("comparisons/<uuid:comparison_id>/dossier.html", DossierPageView.as_view(), name="dossier-page"),
    path("comparisons/<uuid:comparison_id>/dossier.pdf", DossierPdfView.as_view(), name="dossier-pdf"),
    path("comparisons/<uuid:comparison_id>/dispatch", DispatchView.as_view(), name="dispatch"),
    path("comparisons/<uuid:comparison_id>/deliver", DeliverView.as_view(), name="deliver"),
]
