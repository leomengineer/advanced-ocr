from __future__ import annotations

import csv
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import fitz

from .config import FR_START_PAGE, OCR_ZOOM, PDF_PATH, TESSERACT_LANG

HTSUS_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}$")
HTSUS_FUZZY_RE = re.compile(r"\d{4}[.,]\d{2}[.,]\d{2}")
RATE_RE = re.compile(r"(?P<rate>\d+(?:\.\d+)?)\s*%")
HEADING_RE = re.compile(r"^9903\.\d{2}\.\d{2}$")
PART_RE = re.compile(r"Part\s+([A-Z])\.\s*(.+)", re.I)


@dataclass
class OcrWord:
    text: str
    left: int
    top: int
    width: int
    height: int
    conf: float

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    @property
    def cx(self) -> float:
        return self.left + self.width / 2


def pdf_page_to_fr_page(pdf_page_1idx: int) -> int:
    return FR_START_PAGE + pdf_page_1idx - 1


def render_page(pdf_path: Path, pdf_page_1idx: int, zoom: float = OCR_ZOOM) -> Path:
    """Rasterize a PDF page for OCR; returns PNG path in a temp-ish cache dir."""
    out_dir = pdf_path.parent / "sample_pages" / "ocr_cache"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"pdf{pdf_page_1idx:03d}_z{zoom}.png"
    if out.exists():
        return out
    doc = fitz.open(pdf_path)
    page = doc[pdf_page_1idx - 1]
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
    pix.save(out.as_posix())
    return out


def run_tesseract_tsv(image_path: Path, lang: str = TESSERACT_LANG) -> list[OcrWord]:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td) / "page"
        proc = subprocess.run(
            [
                "tesseract",
                str(image_path),
                str(base),
                "-l",
                lang,
                "--psm",
                "6",
                "tsv",
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"tesseract failed: {proc.stderr.strip()}")
        tsv_path = Path(str(base) + ".tsv")
        words: list[OcrWord] = []
        with tsv_path.open(newline="") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                if row.get("level") != "5":
                    continue
                text = (row.get("text") or "").strip()
                if not text:
                    continue
                try:
                    conf = float(row["conf"])
                except ValueError:
                    conf = -1.0
                if conf < 0:
                    continue
                words.append(
                    OcrWord(
                        text=text,
                        left=int(row["left"]),
                        top=int(row["top"]),
                        width=int(row["width"]),
                        height=int(row["height"]),
                        conf=conf,
                    )
                )
        return words


def _normalize_htsus(token: str) -> str | None:
    token = token.replace(",", ".")
    m = HTSUS_FUZZY_RE.search(token)
    if not m:
        return None
    code = m.group(0).replace(",", ".")
    # Fix common OCR slip: 0201.10,05 or missing digit noise already handled
    if HTSUS_RE.match(code):
        return code
    return None


def _detect_part(words: list[OcrWord]) -> tuple[str | None, str | None]:
    # Join early header lines across a generous top band (zoom-independent-ish).
    tops = sorted(w.top for w in words)
    if not tops:
        return None, None
    y_cut = tops[0] + 350
    header = " ".join(w.text for w in sorted(words, key=lambda w: (w.top, w.left)) if w.top < y_cut)
    m = PART_RE.search(header)
    if not m:
        return None, None
    letter = m.group(1).upper()
    title = re.sub(r"\s+", " ", m.group(2)).strip(" :")
    # Keep only the human title before column headers leak in.
    title = re.split(r"\bHTSUS\b|\bDescription\b|\bScope\b", title, maxsplit=1)[0].strip(" :")
    return letter, title


def _column_bounds(words: list[OcrWord]) -> tuple[int, int]:
    """Return (description_left, scope_left) using header labels when present."""
    desc_left = None
    scope_left = None
    for w in words:
        if w.text.lower() == "description":
            desc_left = w.left
        if w.text.lower() in {"scope", "limitations"} and (scope_left is None or w.left > 800):
            scope_left = w.left
    if desc_left is None:
        desc_left = 450
    if scope_left is None:
        scope_left = max(desc_left + 500, 1050)
    return desc_left, scope_left


def _normalize_description(desc: str) -> str:
    """Repair common FR-table OCR order glitches."""
    if not desc:
        return desc
    desc = re.sub(r"\s+", " ", desc).strip(" ,;")

    # Move a leading "described in …" clause after the commodity noun phrase.
    # Important: do NOT use re.I together with [A-Z] (it would match 'of the …').
    m = re.match(
        r"^(?P<clause>(?i:described|other than described)\b.*?\b(?i:note\s+\d+|chapter\s+\d+|HTSUS)\b)"
        r"(?P<tail>.*)$",
        desc,
    )
    if m:
        clause = m.group("clause").strip(" ,;")
        tail = m.group("tail").strip(" ,;")
        # Drop clause debris like 'of the' before the capitalized commodity.
        tail = re.sub(r"^(?i:of the|the)\s+", "", tail).strip(" ,;")
        if re.match(r"^[A-Z]", tail) and len(tail) > 12:
            if re.search(r"(?i)\bdescribed\b", tail):
                desc = tail
            else:
                desc = f"{tail}, {clause}"

    # Commodity noun appears after a clause fragment.
    m = re.search(
        r"^(?P<pre>.+?)\s+(?P<body>(?:Bovine|High-quality|Meat|Articles|Products)\b.*)$",
        desc,
    )
    if m and re.search(r"(?i)\b(?:described|note|chapter)\b", m.group("pre")):
        pre = re.sub(r"^(?i:of the|the)\s+", "", m.group("pre")).strip(" ,;")
        body = m.group("body").strip(" ,;")
        if not re.search(r"(?i)\bdescribed\b", body):
            desc = f"{body}, {pre}" if pre else body
        else:
            desc = body

    desc = re.sub(r"^(?i:of the|the)\s+", "", desc).strip(" ,;")
    return re.sub(r"\s+", " ", desc).strip(" ,;")


def _words_to_text(words: list[OcrWord], line_tol: int = 12) -> str:
    """
    Rebuild reading order by merging nearby y-bands into lines, then LTR within each line.

    Dense FR tables often split a single visual line into staggered OCR tops; naive
    (top, left) sorting then yields 'Bovine and halves … carcasses or' instead of
    'Bovine carcasses and halves, fresh or chilled'.
    """
    if not words:
        return ""
    ordered = sorted(words, key=lambda w: (w.top, w.left))
    lines: list[list[OcrWord]] = []
    for w in ordered:
        if not lines or abs(w.top - lines[-1][0].top) > line_tol:
            lines.append([w])
        else:
            lines[-1].append(w)
    parts = []
    for line in lines:
        line_sorted = sorted(line, key=lambda w: w.left)
        parts.append(" ".join(w.text for w in line_sorted))
    text = " ".join(parts)
    text = re.sub(r"\bHTSUS\b", "", text)
    text = re.sub(r"\s+", " ", text).strip(" |")
    return text


def extract_annex_htsus_table(
    pdf_path: Path,
    pdf_page_1idx: int,
    annex: str = "II",
) -> dict[str, Any]:
    """OCR an Annex II-style HTSUS / Description / Scope Limitations page."""
    image = render_page(pdf_path, pdf_page_1idx)
    words = run_tesseract_tsv(image)
    part_letter, part_title = _detect_part(words)
    desc_left, scope_left = _column_bounds(words)

    anchors = []
    for w in words:
        code = _normalize_htsus(w.text)
        # HTSUS column is the left column; ignore codes that appear inside descriptions.
        if code and w.left < desc_left - 20:
            anchors.append((w, code))
    anchors.sort(key=lambda pair: pair[0].top)

    rows: list[dict[str, Any]] = []
    for i, (anchor, code) in enumerate(anchors):
        next_top = anchors[i + 1][0].top if i + 1 < len(anchors) else None
        # Descriptions usually start a few lines above the HTSUS baseline and end
        # just above the next code. Keep the window anchored to codes, not midpoints.
        y0 = max(0, anchor.top - 50)
        y1 = (next_top - 50) if next_top is not None else (anchor.top + 130)

        desc_words = [
            w
            for w in words
            if y0 <= w.top < y1
            and desc_left - 30 <= w.left < scope_left - 10
            and not HTSUS_RE.match(w.text)
            and w.text.lower() not in {"description", "scope", "limitations", "htsus"}
        ]
        scope_words = [
            w
            for w in words
            if y0 <= w.top < y1
            and w.left >= scope_left - 10
            and w.text.lower() not in {"scope", "limitations"}
        ]
        desc = _normalize_description(_words_to_text(desc_words, line_tol=16))
        scope = _words_to_text(scope_words, line_tol=16) or None

        confs = [anchor.conf] + [w.conf for w in desc_words]
        mean_conf = sum(confs) / max(len(confs), 1)
        rows.append(
            {
                "htsus_subheading": code,
                "description": desc,
                "scope_limitations": scope,
                "annex": annex,
                "annex_part": part_letter,
                "annex_part_title": part_title,
                "source": {
                    "type": "pdf_ocr",
                    "pdf": pdf_path.name,
                    "pdf_page": pdf_page_1idx,
                    "fr_page": pdf_page_to_fr_page(pdf_page_1idx),
                    "image": image.name,
                },
                "ocr_confidence_mean": round(mean_conf / 100.0, 4),
            }
        )

    # Propagate part from page title onto every row (already set); if missing, infer
    # from neighboring sample pages at join time.
    return {
        "pdf_page": pdf_page_1idx,
        "fr_page": pdf_page_to_fr_page(pdf_page_1idx),
        "annex": annex,
        "annex_part": part_letter,
        "annex_part_title": part_title,
        "row_count": len(rows),
        "rows": rows,
    }


_JUNK_ECONOMIES = {
    "applicable",
    "the",
    "articles",
    "products",
    "except",
    "described",
    "headings",
    "subheading",
    "subchapter",
    "note",
}


def extract_heading_rate_table(pdf_path: Path, pdf_page_1idx: int) -> dict[str, Any]:
    """
    OCR Chapter 99 heading table pages that bind economy → heading → rate,
    e.g. 9903.05.22 / Argentina / +10%.
    """
    image = render_page(pdf_path, pdf_page_1idx)
    # Plain text OCR is enough; geometry on these multi-column duty tables is noisy.
    proc = subprocess.run(
        ["tesseract", str(image), "stdout", "-l", TESSERACT_LANG, "--psm", "6"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    text = proc.stdout

    cleaned = text.replace(",", ".")
    # Only treat 9903.05.20–9903.05.84 style economy headings as row anchors.
    # Exception/exclusion headings (9903.05.85+) appear inside descriptions.
    parts = re.split(r"(?=9903\.05\.(?:[2-7]\d|8[0-4])\b)", cleaned)
    rows: list[dict[str, Any]] = []
    economy_hints = re.compile(
        r"product of(?: the)?\s+([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,3})",
        re.I,
    )
    for chunk in parts:
        hm = re.match(r"(9903\.05\.(?:[2-7]\d|8[0-4]))\b", chunk.strip())
        if not hm:
            continue
        heading = hm.group(1)
        em = economy_hints.search(chunk)
        economy = em.group(1).strip() if em else None
        if economy:
            economy = re.sub(r"\s+", " ", economy)
            economy = re.sub(r"(?i)\bapplicable\b", " ", economy)
            economy = re.sub(r"\s+", " ", economy).strip()
            economy = re.split(r"\s+as\b|\s+provided\b|,", economy, maxsplit=1)[0].strip()
            if economy.lower() in _JUNK_ECONOMIES or len(economy) < 3:
                economy = None
            # Truncated multi-word names from OCR wrap.
            fixes = {
                "El": "El Salvador",
                "Dominican": "Dominican Republic",
                "Costa": "Costa Rica",
                "Hong": "Hong Kong, China",
                "New": "New Zealand",
                "Saudi": "Saudi Arabia",
                "South": "South Africa",  # disambiguated later against Korea via heading context
                "Sri": "Sri Lanka",
                "United": "United Kingdom",
                "Trinidad": "Trinidad and Tobago",
            }
            if economy in fixes:
                economy = fixes[economy]
        rates = [float(m.group("rate")) for m in RATE_RE.finditer(chunk)]
        # Prefer the duty add-on near '+ 10%' / '+ 12.5%' rather than any stray percent.
        rate = None
        plus = re.search(r"\+\s*(\d+(?:\.\d+)?)\s*%", chunk)
        if plus:
            rate = float(plus.group(1))
        elif rates:
            rate = rates[0]
        ranges = re.findall(r"(9903\.\d{2}\.\d{2})\s*[-–—]\s*(9903\.\d{2}\.\d{2})", chunk)
        conf = 0.85 if economy and rate is not None else 0.35
        rows.append(
            {
                "heading_subheading": heading,
                "economy": economy,
                "additional_duty_percent": rate,
                "exception_heading_ranges": [{"from": a, "to": b} for a, b in ranges],
                "raw_excerpt": re.sub(r"\s+", " ", chunk)[:400],
                "source": {
                    "type": "pdf_ocr",
                    "pdf": pdf_path.name,
                    "pdf_page": pdf_page_1idx,
                    "fr_page": pdf_page_to_fr_page(pdf_page_1idx),
                    "image": image.name,
                },
                "ocr_confidence_mean": conf,
            }
        )

    return {
        "pdf_page": pdf_page_1idx,
        "fr_page": pdf_page_to_fr_page(pdf_page_1idx),
        "row_count": len(rows),
        "rows": rows,
        "raw_text": text,
    }


def extract_sample_tables(pdf_path: Path = PDF_PATH) -> dict[str, Any]:
    from .config import SAMPLE_ANNEX_PAGES, SAMPLE_HEADING_PAGES

    heading_pages = [extract_heading_rate_table(pdf_path, p) for p in SAMPLE_HEADING_PAGES]
    annex_pages = [extract_annex_htsus_table(pdf_path, p, annex="II") for p in SAMPLE_ANNEX_PAGES]
    return {"heading_rate_pages": heading_pages, "annex_htsus_pages": annex_pages}