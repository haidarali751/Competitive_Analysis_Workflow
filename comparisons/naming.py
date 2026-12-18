"""Turning a customer-supplied company name into a safe filename.

`company_name` reaches a response header through Content-Disposition. A quote
or a CR/LF there is header injection, so the name is reduced to runs of ASCII
letters and digits and nothing else survives.
"""
from __future__ import annotations

import re

_UNSAFE = re.compile(r"[^A-Za-z0-9]+")
MAX_STEM = 40


def filename_stem(company_name: str | None) -> str:
    stem = _UNSAFE.sub("-", company_name or "").strip("-")[:MAX_STEM].strip("-")
    return f"competitive-analysis-{stem}" if stem else "competitive-analysis-report"


def subtitle_for(company_name: str, created_at, source_count: int) -> str:
    bits = []
    if created_at:
        bits.append(created_at.strftime("%d %B %Y"))
    bits.append(f"{source_count} source{'' if source_count == 1 else 's'}")
    return " \u00b7 ".join(bits)
