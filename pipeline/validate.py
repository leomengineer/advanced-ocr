from __future__ import annotations

import re
from typing import Any

HTSUS_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}$")
VALID_RATES = {0.0, 10.0, 12.5}
SCOPE_TOKENS = {"Ex", "Aircraft", "Pharma"}


def _flag(field: str, reason: str, severity: str = "review") -> dict[str, str]:
    return {"field": field, "reason": reason, "severity": severity}


def validate_economy_action(row: dict[str, Any]) -> dict[str, Any]:
    flags = []
    rate = row.get("section_301_rate_percent")
    if rate not in VALID_RATES:
        flags.append(_flag("section_301_rate_percent", f"unexpected rate {rate}; expected one of {sorted(VALID_RATES)}"))
    if not row.get("exempt_annex_ii_parts"):
        flags.append(_flag("exempt_annex_ii_parts", "no Annex II parts parsed from determination clause"))
    if "I" not in (row.get("exempt_annexes") or []) or "II" not in (row.get("exempt_annexes") or []):
        # Most determinations cite both annexes; flag outliers.
        flags.append(_flag("exempt_annexes", f"unusual annex set: {row.get('exempt_annexes')}"))
    conf = 0.95 if not flags else 0.7
    return {**row, "validation_flags": flags, "needs_manual_review": bool(flags), "confidence": conf}


def validate_annex_row(row: dict[str, Any], prev_code: str | None = None) -> dict[str, Any]:
    flags = []
    code = row.get("htsus_subheading") or ""
    if not HTSUS_RE.match(code):
        flags.append(_flag("htsus_subheading", f"invalid HTSUS format: {code!r}", "error"))
    desc = (row.get("description") or "").strip()
    if len(desc) < 12:
        flags.append(_flag("description", "description too short / likely truncated by OCR"))
    # Jumbled OCR often leaves function-word salad with almost no content words.
    content_words = [w for w in re.findall(r"[A-Za-z]{3,}", desc) if w.lower() not in {
        "the", "and", "for", "with", "from", "that", "this", "than", "other", "note", "general",
        "additional", "described", "chapter", "fresh", "chilled", "frozen",
    }]
    if desc and len(content_words) < 2:
        flags.append(_flag("description", "description looks like OCR reading-order damage"))
    if desc.count("HTSUS") > 2:
        flags.append(_flag("description", "description may include leaked header/footer tokens"))
    scope = row.get("scope_limitations")
    if scope and scope not in SCOPE_TOKENS and not any(tok in scope for tok in SCOPE_TOKENS):
        # Free-text scope is possible; only soft-flag unknown tokens.
        if len(scope) <= 3:
            flags.append(_flag("scope_limitations", f"unrecognized short scope token: {scope!r}"))
    if not row.get("annex_part"):
        flags.append(_flag("annex_part", "annex part not detected on page/row"))
    if prev_code and HTSUS_RE.match(prev_code) and HTSUS_RE.match(code):
        if code < prev_code and code[:4] == prev_code[:4]:
            flags.append(_flag("htsus_subheading", f"out-of-order within chapter vs previous {prev_code}"))
    ocr_conf = float(row.get("ocr_confidence_mean") or 0)
    if ocr_conf < 0.75:
        flags.append(_flag("ocr_confidence_mean", f"low mean OCR confidence ({ocr_conf:.2f})"))
    # Numeric sanity: chapter should be 01–99
    if HTSUS_RE.match(code):
        chapter = int(code.split(".")[0][:2])
        if chapter < 1 or chapter > 99:
            flags.append(_flag("htsus_subheading", f"chapter {chapter} outside 01–99", "error"))
    needs = bool(flags)
    conf = min(ocr_conf if ocr_conf else 0.8, 0.55 if any(f["severity"] == "error" for f in flags) else (0.75 if needs else 0.9))
    return {
        **row,
        "validation_flags": flags,
        "needs_manual_review": needs,
        "confidence": round(conf, 4),
    }


def validate_heading_row(row: dict[str, Any]) -> dict[str, Any]:
    flags = []
    heading = row.get("heading_subheading") or ""
    if not re.match(r"^9903\.\d{2}\.\d{2}$", heading):
        flags.append(_flag("heading_subheading", f"unexpected heading format: {heading!r}", "error"))
    rate = row.get("additional_duty_percent")
    if rate is None:
        flags.append(_flag("additional_duty_percent", "rate not detected in OCR text", "error"))
    elif rate not in VALID_RATES:
        flags.append(_flag("additional_duty_percent", f"unexpected numeric rate {rate}"))
    if not row.get("economy"):
        flags.append(_flag("economy", "economy name not detected", "error"))
    ocr_conf = float(row.get("ocr_confidence_mean") or 0)
    if ocr_conf < 0.6:
        flags.append(_flag("ocr_confidence_mean", f"low parse confidence ({ocr_conf:.2f})"))
    needs = bool(flags)
    return {
        **row,
        "validation_flags": flags,
        "needs_manual_review": needs,
        "confidence": round(0.5 if needs else 0.85, 4),
    }


def build_qc_report(
    economy_actions: list[dict[str, Any]],
    annex_rows: list[dict[str, Any]],
    heading_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    review_items = []
    for collection, label in (
        (economy_actions, "economy_action"),
        (annex_rows, "annex_htsus_row"),
        (heading_rows, "heading_rate_row"),
    ):
        for row in collection:
            if row.get("needs_manual_review"):
                review_items.append(
                    {
                        "record_type": label,
                        "key": row.get("economy")
                        or row.get("htsus_subheading")
                        or row.get("heading_subheading"),
                        "source": row.get("source"),
                        "flags": row.get("validation_flags"),
                        "confidence": row.get("confidence"),
                    }
                )

    return {
        "summary": {
            "economy_actions": len(economy_actions),
            "annex_htsus_rows": len(annex_rows),
            "heading_rate_rows": len(heading_rows),
            "flagged_for_review": len(review_items),
            "annex_flag_rate": (
                round(
                    sum(1 for r in annex_rows if r.get("needs_manual_review")) / max(len(annex_rows), 1),
                    4,
                )
            ),
        },
        "checks": [
            "HTSUS format \\d{4}.\\d{2}.\\d{2}",
            "Section 301 rates in {0, 10, 12.5}",
            "Annex II part letters present on economy determinations",
            "OCR mean confidence threshold",
            "Description length / truncation heuristics",
            "Scope limitation token allow-list soft check",
        ],
        "manual_review_queue": review_items,
    }