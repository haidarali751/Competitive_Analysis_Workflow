"""Dossier retrieval and the HTML renderers."""
from __future__ import annotations

import pytest

from comparisons.enums import RunStatus
from comparisons.naming import filename_stem
from comparisons.rendering.web import EmailFragmentRenderer, StandalonePageRenderer

pytestmark = pytest.mark.django_db

COLLECTION = "/api/v1/comparisons"


# --- retrieval --------------------------------------------------------------

def test_dossier_json_returns_payload_and_sources(signed_in, make_comparison, make_dossier):
    customer, client, _ = signed_in()
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    make_dossier(comparison)

    response = client.get(f"{COLLECTION}/{comparison.id}/dossier")
    assert response.status_code == 200
    body = response.json()
    assert body["payload"]["executive_summary"]
    assert len(body["sources"]) == 3
    assert body["delivery_status"] == "not_sent"


def test_dossier_before_completion_is_not_ready(signed_in, make_comparison):
    customer, client, _ = signed_in()
    comparison = make_comparison(customer, status=RunStatus.RUNNING)
    response = client.get(f"{COLLECTION}/{comparison.id}/dossier")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "DOSSIER_NOT_READY"
    assert "running" in response.json()["error"]["message"]


def test_all_three_formats_require_a_token(api, make_comparison, make_dossier):
    comparison = make_comparison(status=RunStatus.COMPLETED)
    make_dossier(comparison)
    for suffix in ("/dossier", "/dossier.html", "/dossier.pdf"):
        assert api.get(f"{COLLECTION}/{comparison.id}{suffix}").status_code == 401


# --- the rendered page ------------------------------------------------------

def test_the_page_is_a_real_html_document(signed_in, make_comparison, make_dossier):
    customer, client, _ = signed_in()
    comparison = make_comparison(customer, status=RunStatus.COMPLETED)
    make_dossier(comparison)

    response = client.get(f"{COLLECTION}/{comparison.id}/dossier.html")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/html")
    html = response.content.decode()
    assert html.startswith("<!DOCTYPE html>")
    assert "<meta charset=\"utf-8\">" in html
    assert "Northwind Analytics" in html


def test_the_page_shows_every_section_and_the_comparison_table(valid_report, report_sources):
    html = StandalonePageRenderer(valid_report(), report_sources,
                                  title="Northwind").render()
    for heading in ("Executive summary", "Company overview", "Competitor analysis",
                    "Market positioning", "Key differentiators",
                    "Strengths and weaknesses", "Opportunities and threats",
                    "Prioritised recommendations", "Sources"):
        assert heading in html, heading
    assert "Side-by-side comparison" in html
    assert "Your company" in html


def test_support_badges_are_rendered(valid_report, report_sources):
    html = StandalonePageRenderer(valid_report(), report_sources).render()
    assert "Sourced" in html and "Inferred" in html and "Not found" in html


def test_a_not_found_claim_survives_rather_than_being_dropped(valid_report, report_sources):
    """"Mark information as unavailable" means it must be visible, not absent."""
    report = valid_report()
    report["comparison"][1]["pricing"] = {
        "value": "not published", "support": "not_found", "source_urls": [],
    }
    html = StandalonePageRenderer(report, report_sources).render()
    assert "not published" in html
    assert "Not found" in html


def test_judgements_render_without_a_badge(valid_report, report_sources):
    report = valid_report()
    report["comparison"][0]["strengths"] = ["A distinctive strength phrase"]
    html = StandalonePageRenderer(report, report_sources).render()
    assert "A distinctive strength phrase" in html


def test_the_renderer_escapes_injected_markup(valid_report, report_sources):
    report = valid_report()
    report["executive_summary"] = "<script>alert('xss')</script> and \"quotes\""
    report["comparison"][0]["name"] = "<img src=x onerror=alert(1)>"

    html = StandalonePageRenderer(report, report_sources).render()

    # The property that matters is that no angle bracket survives unescaped, so
    # nothing the model emitted can become a tag or an attribute. The escaped
    # text may still CONTAIN the string "onerror=..." -- as inert characters
    # inside a table cell -- and asserting on that substring would be testing
    # the payload rather than the escaping.
    assert "<script>alert" not in html
    assert "&lt;script&gt;alert" in html
    assert "<img src=x" not in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html


def test_an_injected_title_is_escaped(valid_report, report_sources):
    html = StandalonePageRenderer(
        valid_report(), report_sources, title="</title><script>bad()</script>"
    ).render()
    assert "<script>bad()" not in html


def test_an_injected_source_url_is_escaped(valid_report):
    sources = [{"url": '"><script>bad()</script>', "title": "evil"}]
    html = StandalonePageRenderer(valid_report(), sources).render()
    assert "<script>bad()" not in html


def test_the_renderer_survives_a_report_with_no_comparison(valid_report, report_sources):
    report = valid_report()
    report["comparison"] = []
    html = StandalonePageRenderer(report, report_sources).render()
    assert "No structured comparison" in html


def test_the_renderer_survives_no_sources(valid_report):
    html = StandalonePageRenderer(valid_report(), []).render()
    assert "No external sources" in html


def test_priority_chips_appear_when_chosen(valid_report, report_sources):
    report = valid_report()
    report["priorities"] = ["pricing", "features"]
    html = StandalonePageRenderer(report, report_sources).render()
    assert "Weighted towards" in html
    assert "Pricing and packaging" in html


def test_repair_notes_are_disclosed_not_hidden(valid_report, report_sources):
    report = valid_report()
    report["_repair_notes"] = ["removed a stray quote before ] on line 42"]
    html = StandalonePageRenderer(report, report_sources).render()
    assert "needed repair" in html
    assert "stray quote" in html


# --- the email fragment -----------------------------------------------------

def test_the_email_fragment_is_a_bare_inline_styled_div(valid_report, report_sources):
    """No <html>, no <head>, no <style>: a mail client strips all three."""
    fragment = EmailFragmentRenderer(valid_report(), report_sources).render()
    assert fragment.startswith("<div style=")
    assert "<!DOCTYPE" not in fragment
    assert "<style>" not in fragment
    assert "Competitive analysis report" in fragment


def test_the_email_fragment_and_the_page_share_their_body(valid_report, report_sources):
    """One builder feeds both, so they cannot drift apart."""
    fragment = EmailFragmentRenderer(valid_report(), report_sources).render()
    page = StandalonePageRenderer(valid_report(), report_sources).render()
    marker = "Northwind leads on price but trails on integrations."
    assert marker in fragment and marker in page
    assert "Side-by-side comparison" in fragment and "Side-by-side comparison" in page


# --- filename safety --------------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    ("Northwind Analytics", "competitive-analysis-Northwind-Analytics"),
    ('evil"; DROP TABLE', "competitive-analysis-evil-DROP-TABLE"),
    ("a\r\nX-Injected: yes", "competitive-analysis-a-X-Injected-yes"),
    ("", "competitive-analysis-report"),
    ("...", "competitive-analysis-report"),
    ("\u20b9\u20b9\u20b9", "competitive-analysis-report"),
])
def test_filename_stem_is_header_safe(name, expected):
    stem = filename_stem(name)
    assert stem == expected
    assert "\r" not in stem and "\n" not in stem and '"' not in stem
