"""The two HTML outputs, both wrapping the same body.

EmailFragmentRenderer   -> what goes in the recipient's inbox
StandalonePageRenderer  -> what GET .../dossier.html serves, and what the PDF
                           renderer rasterises
"""
from __future__ import annotations

from comparisons.rendering.body import (
    ACCENT,
    BORDER,
    DossierBodyBuilder,
    INK,
    MUTED,
    esc,
)


class _BaseRenderer:
    def __init__(self, payload: dict, sources: list | None = None):
        self.payload = payload or {}
        self.sources = sources or []


class EmailFragmentRenderer(_BaseRenderer):
    """An inline-styled <div>, which is all a mail client reliably renders.

    No <html>, no <head>, no <style> block: Gmail strips the first two and
    rewrites the third, so the fragment has to carry its own styling inline.
    """

    WRAPPER = (
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,"
        "Helvetica,Arial,sans-serif;max-width:760px;margin:0 auto;padding:18px;"
        f"color:{INK};line-height:1.5"
    )

    def render(self) -> str:
        body = DossierBodyBuilder(self.payload, self.sources, for_print=False).build()
        return (
            f'<div style="{self.WRAPPER}">'
            '<h1 style="font-size:22px;margin:0 0 18px">Competitive analysis report</h1>'
            f"{body}</div>"
        )


class StandalonePageRenderer(_BaseRenderer):
    """A complete, self-contained HTML document.

    Served to a browser and fed to the PDF renderer, so one layout serves both
    and the downloaded file matches the page it came from.
    """

    SCREEN_CSS = """
    body { margin:0; background:#f1f5f9; }
    .sheet { max-width:860px; margin:24px auto; background:#ffffff;
             padding:34px 38px; border:1px solid #e2e8f0; }
    a { word-break:break-word; }
    @media (max-width:640px) { .sheet { margin:0; padding:20px 16px; border:0; } }
    """

    # No -pdf-keep-in-frame-mode:shrink anywhere. Shrink-to-fit suppresses
    # <thead> repetition, so the comparison header would print on page one only.
    PRINT_CSS = """
    @page { size: a4 portrait; margin: 1.6cm 1.4cm 1.9cm 1.4cm;
            @frame footer { -pdf-frame-content: pageFooter;
                            bottom: 0.9cm; margin-left: 1.4cm;
                            margin-right: 1.4cm; height: 1cm; } }
    body { font-family: DejaVuSans; font-size: 10pt; color: #13151a; }
    table { -pdf-keep-with-next: false; }
    thead { -pdf-repeat: true; }
    """

    def __init__(self, payload: dict, sources: list | None = None,
                 *, title: str = "", subtitle: str = "", for_print: bool = False):
        super().__init__(payload, sources)
        self.title = title
        self.subtitle = subtitle
        self.for_print = for_print

    def title_block(self) -> str:
        heading = esc(self.title) if self.title else "Competitive analysis"
        sub = (
            f'<div style="font-size:12px;color:{MUTED};margin-top:4px">'
            f"{esc(self.subtitle)}</div>"
            if self.subtitle else ""
        )
        return (
            f'<div style="border-bottom:2px solid {BORDER};padding-bottom:12px;'
            f'margin-bottom:6px">'
            f'<div style="font-size:11px;letter-spacing:.08em;text-transform:uppercase;'
            f'color:{ACCENT}">Competitive analysis report</div>'
            f'<h1 style="font-size:23px;margin:6px 0 0;color:{INK}">{heading}</h1>'
            f"{sub}</div>"
        )

    def render(self, *, font_face_css: str = "") -> str:
        body = DossierBodyBuilder(
            self.payload, self.sources, for_print=self.for_print
        ).build()
        css = (font_face_css + self.PRINT_CSS) if self.for_print else self.SCREEN_CSS
        page_title = esc(self.title or "Competitive analysis report")

        footer = (
            '<div id="pageFooter" style="font-size:8pt;color:#64748b;text-align:center">'
            'Page <pdf:pagenumber> of <pdf:pagecount>'
            "</div>"
            if self.for_print else ""
        )
        open_tag = '<div class="sheet">' if not self.for_print else "<div>"

        return (
            "<!DOCTYPE html>"
            '<html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{page_title}</title>"
            f"<style>{css}</style></head><body>"
            f"{footer}{open_tag}{self.title_block()}{body}</div>"
            "</body></html>"
        )
