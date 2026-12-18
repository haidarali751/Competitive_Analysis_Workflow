"""DossierValidator: what a report must be before we call a run completed.

This is the backend's own check, independent of the workflow's. The workflow
validates too, but a workflow is editable from a UI by anyone with access to
n8n; the server must not take its word for it. A report that fails here FAILS
the run -- it is never stored as a quiet success.

Two separate jobs, deliberately not merged:
  * `problem()` answers "is this usable at all" and refuses if not;
  * `scrub()` repairs what can honestly be repaired -- dropping citations we
    never retrieved, and demoting a claim that lost all of them.
"""
from __future__ import annotations

from comparisons.enums import CLAIM_FIELDS, REQUIRED_SECTIONS, SUPPORT_LEVELS

MAX_FEATURES = 8
MAX_JUDGEMENTS = 8


class DossierValidator:
    # --- acceptance ----------------------------------------------------------

    @staticmethod
    def problem(payload) -> str | None:
        """Return a short reason the report is unusable, or None if it is fine."""
        if not isinstance(payload, dict):
            return "report payload is not an object"

        missing = [
            s for s in REQUIRED_SECTIONS if not str(payload.get(s, "") or "").strip()
        ]
        if missing:
            return f"missing or empty sections: {', '.join(sorted(missing))}"

        comparison = payload.get("comparison")
        if not isinstance(comparison, list) or len(comparison) != 3:
            got = len(comparison) if isinstance(comparison, list) else "none"
            return f"comparison must hold 3 entries, got {got}"

        for index, entry in enumerate(comparison):
            if not isinstance(entry, dict):
                return f"comparison entry {index} is not an object"
            if not str(entry.get("name", "") or "").strip():
                return f"comparison entry {index} has no name"
            for field in CLAIM_FIELDS:
                claim = entry.get(field)
                if not isinstance(claim, dict) or "support" not in claim:
                    return f"comparison entry {index} field '{field}' is not a supported claim"

        roles = [e.get("role") for e in comparison]
        if roles.count("customer") != 1:
            return "comparison must name exactly one entry as the customer"

        return None

    # --- repair --------------------------------------------------------------

    @classmethod
    def scrub(cls, payload: dict, allowed_urls) -> dict:
        """Strip invented citations. Returns the same dict, modified in place.

        The model does not get to decide what we retrieved. Any source_urls
        entry outside the retrieved set is dropped, and a claim that ends up
        with no citations at all cannot still describe itself as `sourced`.
        """
        allowed = {u for u in (allowed_urls or []) if isinstance(u, str)}

        entries = payload.get("comparison")
        if not isinstance(entries, list):
            return payload

        cleaned = []
        for entry in entries:
            source = entry if isinstance(entry, dict) else {}
            rebuilt = {
                "name": str(source.get("name") or "unnamed"),
                "role": "customer" if source.get("role") == "customer" else "competitor",
                "key_features": [
                    cls._claim(c, allowed)
                    for c in (source.get("key_features") or [])[:MAX_FEATURES]
                ],
                # Interpretation, not fact: no support marker and no citation.
                # Attaching one to a judgement is exactly the dishonesty the
                # brief warns against.
                "strengths": [str(s) for s in (source.get("strengths") or [])][:MAX_JUDGEMENTS],
                "weaknesses": [str(w) for w in (source.get("weaknesses") or [])][:MAX_JUDGEMENTS],
            }
            for field in CLAIM_FIELDS:
                rebuilt[field] = cls._claim(source.get(field), allowed)
            cleaned.append(rebuilt)

        # Exactly one customer, in trigger order. The workflow is told the order
        # and normally honours it; this makes the guarantee ours.
        if sum(1 for e in cleaned if e["role"] == "customer") != 1:
            for index, entry in enumerate(cleaned):
                entry["role"] = "customer" if index == 0 else "competitor"

        payload["comparison"] = cleaned
        return payload

    @staticmethod
    def _claim(claim, allowed: set[str]) -> dict:
        if not isinstance(claim, dict):
            return {"value": "not published", "support": "not_found", "source_urls": []}

        urls = [
            u for u in (claim.get("source_urls") or [])
            if isinstance(u, str) and u in allowed
        ]
        support = claim.get("support")
        if support not in SUPPORT_LEVELS:
            support = "inferred"
        # A claim that lost every citation cannot still call itself sourced.
        if support == "sourced" and not urls:
            support = "inferred"

        value = claim.get("value")
        if value is None or str(value).strip() == "":
            value = "not published"

        return {"value": str(value), "support": support, "source_urls": urls}
