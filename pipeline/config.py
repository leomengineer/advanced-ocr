from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
OUTPUT = ROOT / "output"
CACHE = OUTPUT / "cache"

DOCUMENT_NUMBER = "2026-15181"
FR_API_URL = f"https://www.federalregister.gov/api/v1/documents/{DOCUMENT_NUMBER}.json"
FR_START_PAGE = 47318

PDF_PATH = DOCS / f"{DOCUMENT_NUMBER}.pdf"
XML_PATH = DOCS / f"{DOCUMENT_NUMBER}.xml"

# Representative sample pages (PDF 1-indexed).
# 20–22: Chapter 99 economy/rate heading table (image graphics)
# 79–80: Annex II Part A HTSUS exemption table
# 209:   Annex II Part I (Argentina) HTSUS exemption table
SAMPLE_HEADING_PAGES = [20, 21, 22]
SAMPLE_ANNEX_PAGES = [79, 80, 209]

# Render scale for OCR (2.5x ≈ 180 dpi on letter pages).
OCR_ZOOM = 2.5
TESSERACT_LANG = "eng"