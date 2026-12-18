"""`GET /`, and the absence of a browser UI.

This API serves JSON and nothing else: no demo client, no static files, no
schema endpoint. That makes `/` the one route with nothing behind it, so it
answers for itself rather than 404-ing the first URL anyone tries.

The second half of this file is the interesting half. "We do not serve a UI" is
the kind of property that erodes quietly -- someone mounts a directory to debug
something, or adds `django.contrib.staticfiles` for an unrelated reason -- and
each of those re-opens a same-origin surface next to a token-bearing API. These
tests make that erosion loud.
"""
from __future__ import annotations

from django.test import Client

client = Client()


def test_root_describes_the_service_instead_of_404ing():
    response = client.get("/")

    assert response.status_code == 200
    body = response.json()
    assert body["service"] == "competitive-analysis"
    assert body["health"] == "/healthz"
    assert body["api_root"] == "/api/v1/"
    assert "README.md" in body["documentation"]


def test_root_does_not_redirect_anywhere():
    """It used to send browsers to a bundled demo client. That client is now a
    local testing aid outside the backend, so a redirect here would point at
    something the server does not have."""
    response = client.get("/")
    assert "Location" not in response


def test_there_is_no_ui_route():
    for attempt in ("/ui/", "/ui/app.html", "/ui/app.js", "/ui/../.env"):
        assert client.get(attempt).status_code == 404, attempt


def test_no_static_file_machinery_is_installed():
    """staticfiles would start serving a directory next to a token-bearing API,
    which is exactly the surface removing the UI was meant to close."""
    from django.conf import settings

    assert "django.contrib.staticfiles" not in settings.INSTALLED_APPS


def test_the_project_serves_no_html_except_what_it_generates():
    """Every route is JSON, except the report renderers and the OAuth
    confirmation page -- both built server-side from escaped values, both under
    `default-src 'none'`. A new HTML route should have to justify itself here.
    """
    import re

    from django.urls import get_resolver

    def routes(resolver, prefix=""):
        for entry in resolver.url_patterns:
            if hasattr(entry, "url_patterns"):
                yield from routes(entry, prefix + str(entry.pattern))
            else:
                yield prefix + str(entry.pattern)

    html_routes = sorted(
        "/" + re.sub(r"<[^>]+>", "{id}", p).rstrip("$")
        for p in routes(get_resolver())
        if ".html" in p
    )
    assert html_routes == ["/api/v1/comparisons/{id}/dossier.html"], html_routes


def test_generated_html_still_forbids_script(client_with_report=None):
    """The one HTML route keeps the strict policy; nothing inherited a looser
    one when the UI policy was deleted."""
    from foundation.http import SecurityHeadersMiddleware

    assert not hasattr(SecurityHeadersMiddleware, "UI_CSP"), (
        "the UI policy is gone; a lingering one would be dead config that looks live"
    )
    doc = SecurityHeadersMiddleware.DOC_CSP
    assert "default-src 'none'" in doc
    assert "script-src" not in doc, "default-src 'none' already covers script"
    assert "'unsafe-inline'" in doc.split("style-src")[1], "only styles may be inline"
