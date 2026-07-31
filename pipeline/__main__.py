from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .config import OUTPUT, PDF_PATH, XML_PATH
from .join import build_relational_model
from .ocr_tables import extract_sample_tables
from .prose import (
    crosscheck_economy_actions,
    extract_economy_actions_from_pdf,
    extract_economy_actions_from_xml,
    extract_note52_exemptions_from_pdf,
    extract_note52_exemptions_from_xml,
)
from .sources import ensure_xml, fetch_document_metadata, source_strategy
from .validate import (
    build_qc_report,
    validate_annex_row,
    validate_economy_action,
    validate_heading_row,
)


def _write(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {path}")


def run_sample(skip_fetch: bool = False, with_xml_crosscheck: bool = False) -> dict:
    OUTPUT.mkdir(parents=True, exist_ok=True)

    meta = {}
    if not skip_fetch:
        try:
            meta = fetch_document_metadata()
            if with_xml_crosscheck:
                ensure_xml()
        except Exception as exc:  # noqa: BLE001 — sample run should continue offline
            print(f"warning: FR API fetch skipped ({exc})", file=sys.stderr)

    if not PDF_PATH.exists():
        raise SystemExit(f"Missing PDF at {PDF_PATH}")

    strategy = source_strategy(meta, xml_crosscheck=with_xml_crosscheck)

    # Primary path: everything from the PDF.
    economy_actions = [
        validate_economy_action(r) for r in extract_economy_actions_from_pdf(PDF_PATH)
    ]
    note52 = extract_note52_exemptions_from_pdf(PDF_PATH)
    tables = extract_sample_tables(PDF_PATH)

    annex_pages = tables["annex_htsus_pages"]
    # Forward-fill part labels only across consecutive PDF pages (continuation sheets).
    last_part = last_title = None
    last_pdf_page = None
    for page in annex_pages:
        consecutive = last_pdf_page is not None and page["pdf_page"] == last_pdf_page + 1
        if page.get("annex_part"):
            last_part, last_title = page["annex_part"], page.get("annex_part_title")
        elif consecutive and last_part:
            page["annex_part"], page["annex_part_title"] = last_part, last_title
        elif not consecutive:
            last_part = last_title = None
        last_pdf_page = page["pdf_page"]
    last_part = last_title = None
    last_pdf_page = None
    for page in reversed(annex_pages):
        consecutive = last_pdf_page is not None and page["pdf_page"] == last_pdf_page - 1
        if page.get("annex_part"):
            last_part, last_title = page["annex_part"], page.get("annex_part_title")
        elif consecutive and last_part:
            page["annex_part"], page["annex_part_title"] = last_part, last_title
        elif not consecutive:
            last_part = last_title = None
        last_pdf_page = page["pdf_page"]

    annex_rows: list[dict] = []
    for page in annex_pages:
        prev = None
        validated_page_rows = []
        for row in page["rows"]:
            if not row.get("annex_part") and page.get("annex_part"):
                row["annex_part"] = page["annex_part"]
                row["annex_part_title"] = page.get("annex_part_title")
            v = validate_annex_row(row, prev_code=prev)
            validated_page_rows.append(v)
            annex_rows.append(v)
            prev = v.get("htsus_subheading")
        page["rows"] = validated_page_rows

    heading_rows: list[dict] = []
    for page in tables["heading_rate_pages"]:
        validated = [validate_heading_row(r) for r in page["rows"]]
        page["rows"] = validated
        heading_rows.extend(validated)

    relational = build_relational_model(economy_actions, annex_rows, heading_rows)
    qc = build_qc_report(economy_actions, annex_rows, heading_rows)

    xml_crosscheck_report = None
    if with_xml_crosscheck:
        if not XML_PATH.exists():
            print("warning: --with-xml-crosscheck set but XML missing; skipping", file=sys.stderr)
        else:
            xml_actions = extract_economy_actions_from_xml(XML_PATH)
            xml_note52 = extract_note52_exemptions_from_xml(XML_PATH)
            xml_crosscheck_report = crosscheck_economy_actions(economy_actions, xml_actions)
            _write(OUTPUT / "09_xml_crosscheck.json", {
                "economy_actions_agreement": xml_crosscheck_report,
                "note52_pdf_count": len(note52),
                "note52_xml_count": len(xml_note52),
            })

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "document": {
            "number": "2026-15181",
            "title": meta.get("title"),
            "fr_pages": f"{meta.get('start_page', 47318)}–{meta.get('end_page', 47662)}",
            "pdf": str(PDF_PATH),
        },
        "sample_scope": {
            "prose_pdf_pages": "1–19 (native text layer)",
            "heading_table_pdf_pages": [p["pdf_page"] for p in tables["heading_rate_pages"]],
            "annex_table_pdf_pages": [p["pdf_page"] for p in tables["annex_htsus_pages"]],
            "note": "Full notice is 345 pages; this run intentionally processes a representative slice.",
        },
        "source_strategy": strategy,
        "counts": qc["summary"],
        "xml_crosscheck": xml_crosscheck_report,
    }

    _write(OUTPUT / "00_manifest.json", manifest)
    _write(OUTPUT / "01_economy_actions.json", economy_actions)
    _write(OUTPUT / "02_note52_exemptions.json", note52)
    _write(OUTPUT / "03_heading_rate_tables_ocr.json", tables["heading_rate_pages"])
    _write(OUTPUT / "04_annex_htsus_tables_ocr.json", tables["annex_htsus_pages"])
    _write(OUTPUT / "05_relational_model.json", relational)
    _write(OUTPUT / "06_qc_report.json", qc)

    demo = {
        "source_pages": [
            {
                "fr_page": p["fr_page"],
                "pdf_page": p["pdf_page"],
                "annex_part": p.get("annex_part"),
                "rows": [
                    {
                        "htsus_subheading": r["htsus_subheading"],
                        "description": r.get("description"),
                        "scope_limitations": r.get("scope_limitations"),
                        "annex_part": r.get("annex_part"),
                        "fr_page": r["source"]["fr_page"],
                        "confidence": r.get("confidence"),
                        "needs_manual_review": r.get("needs_manual_review"),
                        "validation_flags": r.get("validation_flags"),
                    }
                    for r in p["rows"]
                ],
            }
            for p in tables["annex_htsus_pages"]
        ],
        "worked_example": relational.get("worked_example"),
        "qc_summary": qc["summary"],
        "manual_review_preview": qc["manual_review_queue"][:15],
    }
    _write(OUTPUT / "07_demo_slice.json", demo)

    argentina = next((e for e in relational["economies"] if e["economy"] == "Argentina"), None)
    if argentina:
        _write(
            OUTPUT / "08_argentina_query.json",
            {
                "query": (
                    "What Section 301 rate applies to Argentina, and which HTSUS "
                    "subheadings are exempt in this sample?"
                ),
                "answer": {
                    "economy": argentina["economy"],
                    "section_301_rate_percent": argentina["section_301_rate_percent"],
                    "except_as_provided": argentina.get("annex_clause"),
                    "exempt_annex_ii_parts": argentina.get("exempt_annex_ii_parts"),
                    "chapter99_heading": argentina.get("chapter99_heading"),
                    "exempted_subheadings_sample_preview": argentina.get(
                        "exempted_subheadings_sample", []
                    )[:20],
                    "provenance": {
                        "determinations": "pdf_text",
                        "heading_table": "pdf_ocr",
                        "annex_tables": "pdf_ocr",
                    },
                },
                "qc_preview": qc["manual_review_queue"][:10],
            },
        )
    return manifest


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run representative FR 2026-15181 extraction sample")
    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="Use local PDF only (no Federal Register API calls)",
    )
    parser.add_argument(
        "--with-xml-crosscheck",
        action="store_true",
        help="Also parse FR XML and report PDF vs XML agreement (optional; not the primary path)",
    )
    args = parser.parse_args(argv)
    manifest = run_sample(
        skip_fetch=args.skip_fetch,
        with_xml_crosscheck=args.with_xml_crosscheck,
    )
    print("done:", json.dumps(manifest["counts"], indent=2))


if __name__ == "__main__":
    main()
