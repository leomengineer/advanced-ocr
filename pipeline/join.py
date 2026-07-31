from __future__ import annotations

from collections import defaultdict
from typing import Any


def build_relational_model(
    economy_actions: list[dict[str, Any]],
    annex_rows: list[dict[str, Any]],
    heading_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Join prose determinations to annex exemption rows.

    Target shape clients can query:
      economy → rate → annex parts → exempted HTSUS subheadings
    """
    by_part: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in annex_rows:
        part = row.get("annex_part")
        if not part:
            continue
        by_part[part].append(
            {
                "htsus_subheading": row["htsus_subheading"],
                "description": row.get("description"),
                "scope_limitations": row.get("scope_limitations"),
                "fr_page": (row.get("source") or {}).get("fr_page"),
                "pdf_page": (row.get("source") or {}).get("pdf_page"),
                "confidence": row.get("confidence"),
                "needs_manual_review": row.get("needs_manual_review"),
            }
        )

    heading_by_economy = {}
    for row in heading_rows or []:
        eco = row.get("economy")
        if eco and eco not in heading_by_economy:
            heading_by_economy[eco.lower()] = row

    economies = []
    for action in economy_actions:
        parts = action.get("exempt_annex_ii_parts") or []
        linked_parts = []
        exempted = []
        for part in parts:
            part_rows = by_part.get(part, [])
            linked_parts.append(
                {
                    "annex": "II",
                    "part": part,
                    "sample_row_count": len(part_rows),
                    "note": (
                        "Sample pipeline only OCRs representative pages; "
                        "full-document run would attach the complete part inventory."
                        if part in {"A", "I"} and part_rows
                        else "No sample pages loaded for this part in this run."
                        if not part_rows
                        else None
                    ),
                }
            )
            for r in part_rows:
                exempted.append({**r, "annex": "II", "annex_part": part})

        heading = heading_by_economy.get(action["economy"].lower())
        # Soft match for OCR truncations (e.g. "Argentina" exact).
        if heading is None:
            for key, row in heading_by_economy.items():
                if key in action["economy"].lower() or action["economy"].lower() in key:
                    heading = row
                    break

        economies.append(
            {
                "economy": action["economy"],
                "section_301_rate_percent": action["section_301_rate_percent"],
                "rate_net_of_mfn": action.get("rate_net_of_mfn", False),
                "exempt_annexes": action.get("exempt_annexes"),
                "exempt_annex_ii_parts": parts,
                "annex_clause": action.get("annex_clause"),
                "chapter99_heading": {
                    "heading_subheading": heading.get("heading_subheading"),
                    "additional_duty_percent": heading.get("additional_duty_percent"),
                    "exception_heading_ranges": heading.get("exception_heading_ranges"),
                    "source": heading.get("source"),
                }
                if heading
                else None,
                "linked_annex_parts": linked_parts,
                "exempted_subheadings_sample": exempted,
                "provenance": action.get("source"),
                "confidence": action.get("confidence"),
                "needs_manual_review": action.get("needs_manual_review"),
            }
        )

    argentina = next((e for e in economies if e["economy"] == "Argentina"), None)

    return {
        "join_logic": (
            "Determination prose supplies economy, rate, and applicable Annex I/II parts. "
            "Annex II tables supply HTSUS subheadings for each part. "
            "Chapter 99 heading tables corroborate economy→rate and cite exemption heading ranges."
        ),
        "annex_parts_in_sample": sorted(by_part),
        "economies": economies,
        "worked_example": _argentina_example(argentina) if argentina else None,
    }


def _argentina_example(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "narrative": (
            "Argentina is subject to a 10 percent Section 301 tariff except as provided in "
            "Annex I and Annex II, Parts A and I. Part A lists goods of any investigated economy; "
            "Part I lists Argentina-specific exemptions. Querying Argentina therefore unions "
            "subheadings under Parts A and I (plus Annex I rules when fully extracted)."
        ),
        "economy": row["economy"],
        "section_301_rate_percent": row["section_301_rate_percent"],
        "exempt_annex_ii_parts": row["exempt_annex_ii_parts"],
        "chapter99_heading": row.get("chapter99_heading"),
        "exempted_subheadings_sample_count": len(row.get("exempted_subheadings_sample") or []),
        "exempted_subheadings_sample_preview": (row.get("exempted_subheadings_sample") or [])[:8],
    }