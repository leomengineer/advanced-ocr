from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import fitz
from lxml import etree

from .config import FR_START_PAGE, PDF_PATH, XML_PATH

# "impose 10 percent tariffs on products of Argentina, except as provided in Annex I and Annex II, Parts A and I"
DETERMINATION_RE = re.compile(
    r"impose\s+"
    r"(?P<rate>\d+(?:\.\d+)?)\s+percent\s+tariffs"
    r"(?P<net>\s+net\s+of\s+MFN)?"
    r"\s+on\s+products\s+of\s+"
    r"(?P<economy>.+?),\s+"
    r"except\s+as\s+provided\s+in\s+"
    r"(?P<annexes>Annex[^.]*)"
    r"(?:,|\s+of\s+this\s+Notice)",
    re.IGNORECASE | re.DOTALL,
)

PARTS_RE = re.compile(r"Parts?\s+([A-Z](?:\s*,\s*[A-Z])*(?:\s*,?\s*and\s+[A-Z])?)", re.I)
ANNEX_RE = re.compile(r"Annex\s+([IVX]+)", re.I)
NOTE52_RE = re.compile(
    r"\((?P<n>\d+)\)\s+(?P<desc>.+?)\s+\(classifiable in subheading\s+"
    r"(?P<code>\d{4}\.\d{2}\.\d{2})\)",
    re.I,
)


def _parse_parts(annex_clause: str) -> list[str]:
    parts: list[str] = []
    for m in PARTS_RE.finditer(annex_clause):
        chunk = m.group(1).replace(" and ", ", ")
        for token in chunk.split(","):
            token = token.strip().upper()
            if token and token not in parts:
                parts.append(token)
    return parts


def _parse_annexes(annex_clause: str) -> list[str]:
    return [m.group(1).upper() for m in ANNEX_RE.finditer(annex_clause)]


def _normalize_economy(name: str) -> str:
    import unicodedata

    name = unicodedata.normalize("NFC", name)
    name = re.sub(r"\s+", " ", name).strip(" ,;")
    # PDF text sometimes emits 'u' + combining diaeresis instead of 'ü'.
    name = name.replace("Tu¨rkiye", "Türkiye").replace("Türkiye", "Türkiye")
    replacements = {
        "China": "China, People's Republic of",
        "Hong Kong": "Hong Kong, China",
        "South Korea": "South Korea",
        "The Bahamas": "The Bahamas",
        "the Dominican Republic": "Dominican Republic",
        "the European Union": "European Union",
        "Turkiye": "Türkiye",
        "Türkiye": "Türkiye",
    }
    return replacements.get(name, name)


def _parse_determinations(text: str, source: dict[str, Any], confidence: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in DETERMINATION_RE.finditer(text):
        economy = _normalize_economy(m.group("economy"))
        if economy in seen:
            continue
        seen.add(economy)
        annex_clause = re.sub(r"\s+", " ", m.group("annexes")).strip()
        rows.append(
            {
                "economy": economy,
                "section_301_rate_percent": float(m.group("rate")),
                "rate_net_of_mfn": bool(m.group("net")),
                "exempt_annexes": _parse_annexes(annex_clause),
                "exempt_annex_ii_parts": _parse_parts(annex_clause),
                "annex_clause": annex_clause,
                "source": source,
                "confidence": confidence,
            }
        )
    rows.sort(key=lambda r: r["economy"].lower())
    return rows


def pdf_prose_text(
    pdf_path: Path | None = None,
    page_start: int = 1,
    page_end: int = 19,
) -> tuple[str, list[int]]:
    """Extract native PDF text from the prose/determination section (not OCR)."""
    path = pdf_path or PDF_PATH
    doc = fitz.open(path)
    pages_used: list[int] = []
    chunks: list[str] = []
    for i in range(page_start - 1, min(page_end, doc.page_count)):
        text = doc[i].get_text("text")
        if text.strip():
            pages_used.append(i + 1)
            chunks.append(text)
    return re.sub(r"\s+", " ", " ".join(chunks)), pages_used


def extract_economy_actions_from_pdf(
    pdf_path: Path | None = None,
    page_start: int = 1,
    page_end: int = 19,
) -> list[dict[str, Any]]:
    """Primary path: economy → rate → annex parts from PDF prose text."""
    path = pdf_path or PDF_PATH
    text, pages = pdf_prose_text(path, page_start=page_start, page_end=page_end)
    fr_pages = [FR_START_PAGE + p - 1 for p in pages]
    return _parse_determinations(
        text,
        source={
            "type": "pdf_text",
            "pdf": path.name,
            "pdf_pages": pages,
            "fr_pages": fr_pages,
            "pattern": "determination_except_as_provided",
            "note": "Native PDF text layer (not OCR).",
        },
        confidence=0.9,
    )


def extract_note52_exemptions_from_pdf(
    pdf_path: Path | None = None,
    page_start: int = 35,
    page_end: int = 50,
) -> list[dict[str, Any]]:
    """Note 52 classifiable-in-subheading lists from PDF text pages."""
    path = pdf_path or PDF_PATH
    text, pages = pdf_prose_text(path, page_start=page_start, page_end=page_end)
    out = []
    for m in NOTE52_RE.finditer(text):
        out.append(
            {
                "list_index": int(m.group("n")),
                "htsus_subheading": m.group("code"),
                "description": m.group("desc").strip().rstrip(","),
                "source": {
                    "type": "pdf_text",
                    "pdf": path.name,
                    "pdf_pages": pages,
                    "note": "U.S. note 52 prose list from PDF text layer",
                },
                "confidence": 0.9,
            }
        )
    return out


def _xml_text(path: Path) -> str:
    root = etree.parse(str(path)).getroot()
    text = " ".join(t for t in root.xpath("//text()") if t and t.strip())
    return re.sub(r"\s+", " ", text)


def extract_economy_actions_from_xml(xml_path: Path | None = None) -> list[dict[str, Any]]:
    """Optional cross-check path when FR full-text XML exists."""
    path = xml_path or XML_PATH
    return _parse_determinations(
        _xml_text(path),
        source={
            "type": "federal_register_xml",
            "path": str(path.name),
            "pattern": "determination_except_as_provided",
        },
        confidence=0.95,
    )


def extract_note52_exemptions_from_xml(xml_path: Path | None = None) -> list[dict[str, Any]]:
    path = xml_path or XML_PATH
    text = _xml_text(path)
    out = []
    for m in NOTE52_RE.finditer(text):
        out.append(
            {
                "list_index": int(m.group("n")),
                "htsus_subheading": m.group("code"),
                "description": m.group("desc").strip().rstrip(","),
                "source": {"type": "federal_register_xml", "note": "U.S. note 52 prose list"},
                "confidence": 0.98,
            }
        )
    return out


def crosscheck_economy_actions(
    pdf_rows: list[dict[str, Any]],
    xml_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare PDF-primary extractions against XML when both are available."""
    pdf_by = {r["economy"]: r for r in pdf_rows}
    xml_by = {r["economy"]: r for r in xml_rows}
    only_pdf = sorted(set(pdf_by) - set(xml_by))
    only_xml = sorted(set(xml_by) - set(pdf_by))
    mismatches = []
    for eco in sorted(set(pdf_by) & set(xml_by)):
        a, b = pdf_by[eco], xml_by[eco]
        diffs = {}
        if a["section_301_rate_percent"] != b["section_301_rate_percent"]:
            diffs["rate"] = [a["section_301_rate_percent"], b["section_301_rate_percent"]]
        if a.get("exempt_annex_ii_parts") != b.get("exempt_annex_ii_parts"):
            diffs["parts"] = [a.get("exempt_annex_ii_parts"), b.get("exempt_annex_ii_parts")]
        if a.get("rate_net_of_mfn") != b.get("rate_net_of_mfn"):
            diffs["net_of_mfn"] = [a.get("rate_net_of_mfn"), b.get("rate_net_of_mfn")]
        if diffs:
            mismatches.append({"economy": eco, "pdf_vs_xml": diffs})
    return {
        "pdf_count": len(pdf_rows),
        "xml_count": len(xml_rows),
        "only_in_pdf": only_pdf,
        "only_in_xml": only_xml,
        "mismatches": mismatches,
        "agreement_rate": round(
            (len(set(pdf_by) & set(xml_by)) - len(mismatches)) / max(len(set(pdf_by) | set(xml_by)), 1),
            4,
        ),
    }


# Back-compat aliases used by older call sites.
def extract_economy_actions(xml_path: Path | None = None) -> list[dict[str, Any]]:
    return extract_economy_actions_from_xml(xml_path)


def extract_note52_exemptions(xml_path: Path | None = None) -> list[dict[str, Any]]:
    return extract_note52_exemptions_from_xml(xml_path)
