"""PDF, in process.

xhtml2pdf over reportlab: pure Python, so one code path serves Windows and the
container alike. Headless Chrome would add ~300 MB of chromium to the image;
WeasyPrint needs GTK/Pango, which Windows does not ship. The price is that
border-radius and white-space:nowrap are ignored, so support badges render
square -- an acceptable trade for having no system dependency at all.
"""
from __future__ import annotations

import io
import logging
from pathlib import Path

from comparisons.rendering.web import StandalonePageRenderer

logger = logging.getLogger(__name__)

FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
FONT_FAMILY = "DejaVuSans"

_REGISTERED: bool | None = None


class ReportRenderError(RuntimeError):
    """The PDF could not be produced. The HTML is still perfectly good."""


class DossierPdfRenderer:
    """Render the standalone page to an A4 PDF."""

    def __init__(self, payload: dict, sources: list | None = None,
                 *, title: str = "", subtitle: str = ""):
        self.payload = payload or {}
        self.sources = sources or []
        self.title = title
        self.subtitle = subtitle

    # --- fonts ---------------------------------------------------------------

    @staticmethod
    def _register_fonts() -> bool:
        """Register DejaVu with reportlab. Idempotent, and cached.

        Necessary because the stored reports contain the rupee sign (U+20B9),
        which no Latin-1 font has: reportlab's built-in Type1 faces and its
        bundled Vera TTFs were all probed and none carries the glyph, so a
        rupee price would draw as a black box on exactly the report being
        demonstrated.
        """
        global _REGISTERED
        if _REGISTERED is not None:
            return _REGISTERED
        try:
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont

            regular = FONT_DIR / "DejaVuSans.ttf"
            bold = FONT_DIR / "DejaVuSans-Bold.ttf"
            if not regular.is_file():
                _REGISTERED = False
                return False
            pdfmetrics.registerFont(TTFont(FONT_FAMILY, str(regular)))
            if bold.is_file():
                pdfmetrics.registerFont(TTFont(f"{FONT_FAMILY}-Bold", str(bold)))
                pdfmetrics.registerFontFamily(
                    FONT_FAMILY, normal=FONT_FAMILY, bold=f"{FONT_FAMILY}-Bold"
                )
            _REGISTERED = True
        except Exception:
            logger.warning("font_registration_failed", exc_info=True)
            _REGISTERED = False
        return _REGISTERED

    @staticmethod
    def _font_face_css() -> str:
        """Declare the face to xhtml2pdf as well.

        Registering with reportlab alone is NOT enough: xhtml2pdf resolves
        font-family through its own stylesheet and silently substitutes
        Helvetica for a name it has not been shown here.
        """
        regular = (FONT_DIR / "DejaVuSans.ttf").as_posix()
        bold = (FONT_DIR / "DejaVuSans-Bold.ttf").as_posix()
        css = f"@font-face {{ font-family: {FONT_FAMILY}; src: url('{regular}'); }}"
        if (FONT_DIR / "DejaVuSans-Bold.ttf").is_file():
            css += (
                f"@font-face {{ font-family: {FONT_FAMILY}; src: url('{bold}');"
                f" font-weight: bold; }}"
            )
        return css

    # --- render --------------------------------------------------------------

    def render(self) -> bytes:
        self._register_fonts()

        html = StandalonePageRenderer(
            self.payload, self.sources,
            title=self.title, subtitle=self.subtitle, for_print=True,
        ).render(font_face_css=self._font_face_css())

        try:
            from xhtml2pdf import pisa
        except Exception as exc:  # pragma: no cover - import guard
            raise ReportRenderError(f"PDF engine unavailable: {exc}") from exc

        buffer = io.BytesIO()
        result = pisa.CreatePDF(
            src=html, dest=buffer, encoding="utf-8", default_css=None
        )
        if result.err:
            raise ReportRenderError(f"PDF generation reported {result.err} error(s)")

        data = buffer.getvalue()
        if not data.startswith(b"%PDF"):
            raise ReportRenderError("PDF generation produced no document")
        return data
