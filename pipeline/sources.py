from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import requests

from .config import DOCS, FR_API_URL, XML_PATH


def fetch_document_metadata(force: bool = False) -> dict[str, Any]:
    """Fetch Federal Register API metadata; cache under docs/."""
    cache = DOCS / "2026-15181.meta.json"
    if cache.exists() and not force:
        return json.loads(cache.read_text())
    resp = requests.get(FR_API_URL, timeout=60, headers={"User-Agent": "tariff-extract-sample/0.1"})
    resp.raise_for_status()
    data = resp.json()
    cache.write_text(json.dumps(data, indent=2))
    return data


def ensure_xml(force: bool = False) -> Path:
    """Download official full-text XML when available (optional cross-check only)."""
    if XML_PATH.exists() and not force:
        return XML_PATH
    meta = fetch_document_metadata(force=force)
    url = meta.get("full_text_xml_url")
    if not url:
        raise RuntimeError("Federal Register metadata has no full_text_xml_url")
    resp = requests.get(url, timeout=120, headers={"User-Agent": "tariff-extract-sample/0.1"})
    resp.raise_for_status()
    XML_PATH.write_bytes(resp.content)
    return XML_PATH


def source_strategy(meta: dict[str, Any] | None = None, xml_crosscheck: bool = False) -> dict[str, Any]:
    """Declare source routing for the sample / production pipeline."""
    meta = meta or (fetch_document_metadata() if (DOCS / "2026-15181.meta.json").exists() else {})
    xml_available = bool(meta.get("full_text_xml_url") or XML_PATH.exists())
    return {
        "document_number": meta.get("document_number", "2026-15181"),
        "primary": "pdf",
        "pdf_url": meta.get("pdf_url"),
        "full_text_xml_url": meta.get("full_text_xml_url"),
        "layers": {
            "economy_determinations": "pdf_text",
            "heading_rate_tables": "pdf_ocr",
            "annex_htsus_tables": "pdf_ocr",
            "xml_crosscheck": xml_crosscheck and xml_available,
        },
        "rationale": (
            "PDF is primary: born-digital prose uses the PDF text layer; image annex tables use "
            "render+OCR. Federal Register full-text XML, when present, is an optional prose "
            "cross-check only — annex product tables in this notice are embedded graphics either way."
        ),
    }