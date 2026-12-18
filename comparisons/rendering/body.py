"""DossierBodyBuilder: the one renderer.

Email HTML, the standalone page and the PDF are all built from the fragment
this class produces, so the report a customer reads on screen, the file they
download and the message in the recipient's inbox cannot drift apart.

Everything is inline-styled. Not a stylistic choice: mail clients strip <style>
blocks, and the email fragment and the page have to be the same markup for the
guarantee above to hold.

EVERY interpolated value passes through html.escape. The content here is model
output derived from third-party web pages -- the least trustworthy input in the
system.
"""
from __future__ import annotations

import html

from comparisons.enums import Priority

SECTION_TITLES = (
    ("executive_summary", "Executive summary"),
    ("company_overview", "Company overview"),
    ("competitor_analysis", "Competitor analysis"),
    ("market_positioning", "Market positioning"),
    ("key_differentiators", "Key differentiators"),
    ("strengths_weaknesses", "Strengths and weaknesses"),
    ("opportunities_threats", "Opportunities and threats"),
    ("recommendations", "Prioritised recommendations"),
)

COMPARISON_ROWS = (
    ("profile", "Profile"),
    ("target_customer", "Target customer"),
    ("key_features", "Key features"),
    ("pricing", "Pricing"),
    ("positioning", "Positioning"),
    ("go_to_market", "Go to market"),
    ("strengths", "Strengths"),
    ("weaknesses", "Weaknesses"),
)

INK = "#0f172a"
MUTED = "#64748b"
ACCENT = "#4338ca"
ACCENT_SOFT = "#eef2ff"
BORDER = "#e2e8f0"
CARD_BG = "#ffffff"
ZEBRA = "#f8fafc"
HILITE = "#fffbeb"

SUPPORT_BADGE = {
    "sourced":   ("Sourced", "#065f46", "#d1fae5"),
    "inferred":  ("Inferred", "#92400e", "#fef3c7"),
    "not_found": ("Not found", "#991b1b", "#fee2e2"),
}

PRIORITY_LABELS = {p.value: p.label for p in Priority}


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


class DossierBodyBuilder:
    """Build the shared HTML fragment from a dossier payload."""

    def __init__(self, payload: dict, sources: list | None = None, *, for_print: bool = False):
        self.payload = payload or {}
        self.sources = sources or []
        # The PDF path needs the vendored font named explicitly; the screen and
        # email paths want the reader's own system stack.
        self.for_print = for_print

    @property
    def font_stack(self) -> str:
        if self.for_print:
            return "DejaVuSans"
        return ("-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,"
                "Helvetica,Arial,sans-serif")

    # --- small parts ---------------------------------------------------------

    def badge(self, support: str) -> str:
        label, fg, bg = SUPPORT_BADGE.get(
            support, ("Unverified", "#334155", "#e2e8f0")
        )
        return (
            f'<span style="display:inline-block;padding:1px 6px;margin-left:6px;'
            f'font-size:10px;font-weight:700;letter-spacing:.02em;'
            f'color:{fg};background:{bg}">{esc(label)}</span>'
        )

    def claim(self, claim: dict | None) -> str:
        """A value, how well it is supported, and where it came from."""
        if not isinstance(claim, dict):
            return f'<span style="color:{MUTED}">&mdash;</span>'

        value = esc(claim.get("value") or "not published")
        support = str(claim.get("support") or "inferred")
        out = [f'<span style="color:{INK}">{value}</span>', self.badge(support)]

        urls = [u for u in (claim.get("source_urls") or []) if isinstance(u, str)]
        if urls:
            links = " ".join(
                f'<a href="{esc(u)}" style="color:{ACCENT};text-decoration:underline">'
                f"[{i + 1}]</a>"
                for i, u in enumerate(urls[:4])
            )
            out.append(f'<div style="margin-top:3px;font-size:11px">{links}</div>')
        return "".join(out)

    def claim_list(self, claims) -> str:
        if not isinstance(claims, list) or not claims:
            return f'<span style="color:{MUTED}">&mdash;</span>'
        items = "".join(
            f'<li style="margin:0 0 5px">{self.claim(c)}</li>' for c in claims[:8]
        )
        return f'<ul style="margin:0;padding-left:16px">{items}</ul>'

    @staticmethod
    def judgement_list(values) -> str:
        """Strengths and weaknesses: plain strings, no badge, no citation.

        These are the model's interpretation. Marking a judgement as `sourced`
        would be precisely the dishonesty the brief warns against, so the type
        itself is different from a claim.
        """
        if not isinstance(values, list) or not values:
            return f'<span style="color:{MUTED}">&mdash;</span>'
        items = "".join(
            f'<li style="margin:0 0 4px">{esc(v)}</li>' for v in values[:8]
        )
        return f'<ul style="margin:0;padding-left:16px">{items}</ul>'

    def heading(self, text: str, *, size: str = "15px") -> str:
        return (
            f'<h2 style="font-size:{size};font-weight:700;color:{ACCENT};'
            f'margin:22px 0 8px">{esc(text)}</h2>'
        )

    def paragraphs(self, raw: str, *, size: str = "13.5px") -> str:
        text = str(raw or "").strip()
        if not text:
            return ""
        blocks = [b.strip() for b in text.split("\n\n") if b.strip()] or [text]
        return "".join(
            f'<p style="margin:0 0 9px;font-size:{size};line-height:1.55;'
            f'color:{INK}">{esc(b)}</p>'
            for b in blocks
        )

    def priority_chips(self) -> str:
        chosen = self.payload.get("priorities") or self.payload.get("analysis_priorities")
        if not isinstance(chosen, list) or not chosen:
            return ""
        chips = "".join(
            f'<span style="display:inline-block;padding:2px 8px;margin:0 5px 5px 0;'
            f'font-size:11px;color:{ACCENT};background:{ACCENT_SOFT};'
            f'border:1px solid {BORDER}">'
            f"{esc(PRIORITY_LABELS.get(str(p), str(p)))}</span>"
            for p in chosen[:5]
        )
        return (
            f'<div style="margin:0 0 14px">'
            f'<div style="font-size:11px;color:{MUTED};margin-bottom:4px">'
            f"Weighted towards</div>{chips}</div>"
        )

    # --- the comparison table ------------------------------------------------

    def comparison_table(self) -> str:
        entries = self.payload.get("comparison")
        if not isinstance(entries, list) or not entries:
            return (
                f'<p style="font-size:13px;color:{MUTED}">'
                "No structured comparison was produced for this run.</p>"
            )

        head_cells = [
            f'<th style="text-align:left;padding:8px 10px;font-size:11px;'
            f'text-transform:uppercase;letter-spacing:.04em;color:{MUTED};'
            f'border-bottom:2px solid {BORDER};width:120px">Dimension</th>'
        ]
        for entry in entries:
            is_customer = (entry or {}).get("role") == "customer"
            name = esc((entry or {}).get("name") or "unnamed")
            tag = (
                f'<div style="font-size:10px;font-weight:400;color:{MUTED};'
                f'margin-top:2px">{"Your company" if is_customer else "Competitor"}</div>'
            )
            head_cells.append(
                f'<th style="text-align:left;padding:8px 10px;font-size:13px;'
                f'color:{INK};border-bottom:2px solid {BORDER};'
                f'background:{HILITE if is_customer else "transparent"}">'
                f"{name}{tag}</th>"
            )

        rows = []
        for index, (key, label) in enumerate(COMPARISON_ROWS):
            cells = [
                f'<td style="padding:9px 10px;font-size:11px;font-weight:700;'
                f'color:{MUTED};vertical-align:top;'
                f'border-bottom:1px solid {BORDER}">{esc(label)}</td>'
            ]
            for entry in entries:
                entry = entry or {}
                if key == "key_features":
                    content = self.claim_list(entry.get(key))
                elif key in ("strengths", "weaknesses"):
                    content = self.judgement_list(entry.get(key))
                else:
                    content = self.claim(entry.get(key))
                highlight = HILITE if entry.get("role") == "customer" else (
                    ZEBRA if index % 2 else CARD_BG
                )
                cells.append(
                    f'<td style="padding:9px 10px;font-size:12.5px;vertical-align:top;'
                    f'border-bottom:1px solid {BORDER};background:{highlight}">'
                    f"{content}</td>"
                )
            rows.append(f"<tr>{''.join(cells)}</tr>")

        return (
            '<table style="width:100%;border-collapse:collapse;margin:4px 0 8px" '
            'cellpadding="0" cellspacing="0">'
            f"<thead><tr>{''.join(head_cells)}</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
        )

    # --- evidence ------------------------------------------------------------

    def legend(self) -> str:
        return (
            f'<div style="margin:10px 0 0;padding:8px 10px;background:{ZEBRA};'
            f'border:1px solid {BORDER};font-size:11px;color:{MUTED}">'
            "<strong>How to read this.</strong> "
            f"{self.badge('sourced')} a retrieved page states it. "
            f"{self.badge('inferred')} our reading of the evidence. "
            f"{self.badge('not_found')} the research could not establish it &mdash; "
            "it is reported as unavailable rather than guessed. "
            "Strengths and weaknesses are interpretation and carry no sources."
            "</div>"
        )

    def sources_list(self) -> str:
        if not self.sources:
            return (
                f'<p style="font-size:12px;color:{MUTED}">'
                "No external sources were retrieved for this run.</p>"
            )
        items = []
        for index, source in enumerate(self.sources, start=1):
            source = source if isinstance(source, dict) else {}
            url = esc(source.get("url") or "")
            title = esc(source.get("title") or source.get("url") or "untitled")
            items.append(
                f'<li style="margin:0 0 5px;font-size:11.5px;line-height:1.45">'
                f'<span style="color:{MUTED}">[{index}]</span> '
                f'<a href="{url}" style="color:{ACCENT};text-decoration:underline">'
                f"{title}</a>"
                f'<div style="color:{MUTED};word-break:break-all">{url}</div></li>'
            )
        return f'<ol style="margin:0;padding-left:18px;list-style:none">{"".join(items)}</ol>'

    # --- assembly ------------------------------------------------------------

    def build(self) -> str:
        parts: list[str] = [self.priority_chips()]

        repairs = self.payload.get("_repair_notes")
        if isinstance(repairs, list) and repairs:
            # A salvaged report is never passed off as pristine.
            notes = "; ".join(esc(n) for n in repairs[:5])
            parts.append(
                f'<div style="margin:0 0 14px;padding:8px 10px;background:#fef3c7;'
                f'border:1px solid #fcd34d;font-size:11px;color:#92400e">'
                f"<strong>Note.</strong> The model's output needed repair before it "
                f"could be parsed: {notes}.</div>"
            )

        for key, title in SECTION_TITLES:
            text = self.payload.get(key)
            if not str(text or "").strip():
                continue
            parts.append(self.heading(title))
            parts.append(self.paragraphs(text))
            if key == "executive_summary":
                parts.append(self.heading("Side-by-side comparison"))
                parts.append(self.comparison_table())
                parts.append(self.legend())

        parts.append(self.heading("Sources"))
        parts.append(self.sources_list())
        return "".join(p for p in parts if p)
