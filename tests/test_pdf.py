"""The PDF path.

The rupee tests are not decoration: the stored reports contain U+20B9, no
Latin-1 font has that glyph, and without the vendored DejaVu face it would
draw as a black box on exactly the report used for the demo.
"""
from __future__ import annotations

import pytest

from comparisons.enums import RunStatus
from comparisons.rendering.print import FONT_DIR, DossierPdfRenderer

pytestmark = pytest.mark.django_db

COLLECTION = "/api/v1/comparisons"


def render(valid_report, report_sources, **kwargs) -> bytes:
    return DossierPdfRenderer(
        valid_report(), report_sources, title="Northwind Analytics", **kwargs
    ).render()


def test_the_vendored_fonts_are_present():
    assert (FONT_DIR / "DejaVuSans.ttf").is_file()
    assert (FONT_DIR / "DejaVuSans-Bold.ttf").is_file()
    assert (FONT_DIR / "LICENSE").is_file()


def test_it_renders_a_pdf(valid_report, report_sources):
    pdf = render(valid_report, report_sources)
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 4000


def test_the_unicode_font_is_embedded(valid_report, report_sources):
    """If DejaVu is not embedded, xhtml2pdf silently substituted Helvetica."""
    pdf = render(valid_report, report_sources)
    assert b"DejaVuSans" in pdf


def test_rupee_en_dash_and_curly_quotes_render(valid_report, report_sources):
    report = valid_report()
    report["comparison"][0]["pricing"] = {
        "value": "\u20b9299\u2013\u20b9999/month (\u201centerprise\u201d tier)",
        "support": "sourced",
        "source_urls": ["https://northwind.example.com/pricing"],
    }
    pdf = DossierPdfRenderer(report, report_sources, title="Northwind").render()
    assert pdf.startswith(b"%PDF")
    assert b"DejaVuSans" in pdf


def test_the_pdf_carries_page_numbers(valid_report, report_sources):
    pdf = render(valid_report, report_sources, subtitle="18 December 2026 \u00b7 3 sources")
    assert pdf.startswith(b"%PDF")
    # pdf:pagenumber is resolved at render time, so its literal must be gone.
    assert b"<pdf:pagenumber>" not in pdf


def test_the_endpoint_returns_a_pdf_attachment(signed_in, make_comparison, make_dossier):
    customer, client, _ = signed_in()
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    make_dossier(comparison)

    response = client.get(f"{COLLECTION}/{comparison.id}/dossier.pdf")
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert "attachment;" in response["Content-Disposition"]
    assert "Northwind-Analytics.pdf" in response["Content-Disposition"]


def test_a_hostile_company_name_cannot_inject_a_header(
    signed_in, make_comparison, make_dossier
):
    customer, client, _ = signed_in()
    comparison = make_comparison(
        customer, status=RunStatus.COMPLETED,
        company_name='Evil"\r\nX-Injected: yes\r\nFoo: ',
    )
    make_dossier(comparison)

    response = client.get(f"{COLLECTION}/{comparison.id}/dossier.pdf")
    assert response.status_code == 200
    disposition = response["Content-Disposition"]
    assert "\r" not in disposition and "\n" not in disposition
    assert "X-Injected" not in response.headers


def test_the_pdf_before_the_report_exists_is_not_ready(signed_in, make_comparison):
    customer, client, _ = signed_in()
    comparison = make_comparison(customer, status=RunStatus.RUNNING)
    response = client.get(f"{COLLECTION}/{comparison.id}/dossier.pdf")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "DOSSIER_NOT_READY"


def test_a_report_with_no_sources_still_renders(valid_report):
    pdf = DossierPdfRenderer(valid_report(), [], title="Northwind").render()
    assert pdf.startswith(b"%PDF")
