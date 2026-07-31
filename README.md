# Section 301 / HTSUS Extraction Sample — FR 2026-15181

Sample pipeline for:

[Notice of Actions in Section 301 Investigations…](https://www.federalregister.gov/documents/2026/07/28/2026-15181/notice-of-actions-in-section-301-investigations-of-acts-policies-and-practices-of-various-economies)

**345 pages** (FR 47318–47662). The first ~19 pages are prose determinations; most of the rest is Annex I / Annex II HTSUS material. This repo processes a representative PDF slice (prose + heading-rate tables + Annex II Part A + Annex II Part I Argentina), emits structured JSON with provenance, joins economy → rate → annex parts → exempted subheadings, and writes a QC report of uncertain fields.

**Primary path is the PDF.** FR full-text XML is an optional prose cross-check when available.

---

## Output

```bash
python -m pipeline --skip-fetch
```

| File | Contents |
|------|----------|
| `output/00_manifest.json` | Scope, source strategy, counts |
| `output/01_economy_actions.json` | Economy → rate → Annex I/II parts (**PDF text**) |
| `output/02_note52_exemptions.json` | Note 52 “classifiable in subheading …” (**PDF text**) |
| `output/03_heading_rate_tables_ocr.json` | Ch. 99 heading/economy/rate rows (**PDF OCR**) |
| `output/04_annex_htsus_tables_ocr.json` | Annex II HTSUS rows with page provenance (**PDF OCR**) |
| `output/05_relational_model.json` | Joined query model + Argentina example |
| `output/06_qc_report.json` | Validation summary + manual-review queue |
| `output/07_demo_slice.json` | Compact annex-page slice |
| `output/08_argentina_query.json` | Economy → rate → parts → subheadings example |
| `output/09_xml_crosscheck.json` | Only if `--with-xml-crosscheck` |

### Argentina example

From the PDF determination prose:

> …impose **10 percent** tariffs on products of **Argentina**, except as provided in **Annex I and Annex II, Parts A and I**…

Annex II image tables list exempted HTSUS subheadings under those parts. The relational output unions Part A (any investigated economy) with Part I (Argentina-specific) and attaches the Chapter 99 heading (`9903.05.22`, +10%) from the OCR’d heading table.

---

## Approach

```text
                         ┌─────────────────────────────────┐
                         │ PDF (govinfo / local)           │
                         └─────────────┬───────────────────┘
                ┌──────────────────────┼──────────────────────┐
                ▼                      ▼                      ▼
     prose pages 1–19         heading tables          annex tables
     native text layer        render → OCR            render → OCR
                │                      │                      │
                ▼                      ▼                      ▼
     economy → rate → parts   9903.05.xx ↔ rate      HTSUS rows +
                                                     fr_page provenance
                └──────────────────────┼──────────────────────┘
                                       ▼
                          validate → flag uncertain rows
                                       ▼
                         relational join + QC report + JSON

Optional: FR full-text XML ──▶ cross-check prose only (not primary)
```

### Source routing

| Layer | Primary | Optional |
|-------|---------|----------|
| Economy determinations | PDF text layer | FR XML cross-check |
| Note 52 lists | PDF text layer | FR XML cross-check |
| Ch. 99 heading/rate tables | PDF OCR (image graphics) | — |
| Annex I/II HTSUS tables | PDF OCR (image graphics) | — |

PDF is primary because annex product tables in this notice are embedded graphics, and many related schedules will only exist as PDFs (text or scanned). When FR publishes full-text XML, it can corroborate prose cheaply; it does not replace annex-table OCR for this document.

### Prose (PDF text)

Native text from pages 1–19 yields each economy determination:

- section 301 rate (`10` / `12.5`, including “net of MFN”)
- annex references (`Annex I`, `Annex II`)
- Annex II part letters (`A`, `I`, `F`, …)

### Tables (PDF OCR)

Configured sample pages (`pipeline/config.py`):

| PDF page | FR page | Content |
|----------|---------|---------|
| 20–22 | 47337–47339 | Ch. 99 heading table: economy + duty rate + exception ranges |
| 79–80 | 47396–47397 | Annex II **Part A** HTSUS / description / scope |
| 209 | 47526 | Annex II **Part I — Goods of Argentina** |

Annex pages use Tesseract TSV word boxes: detect part header, column bounds (`HTSUS` / `Description` / `Scope Limitations`), anchor rows on subheading codes, stitch multi-line descriptions. Provenance is attached at extract time (`pdf_page`, `fr_page`).

### Relational join

```text
economy_actions.exempt_annex_ii_parts
        └─▶ annex_htsus_rows where annex_part ∈ parts
heading_rate_rows corroborate economy ↔ rate ↔ 9903.05.xx
```

### Validation / QC

Every row is validated; failures go to a manual-review queue:

- HTSUS pattern `\d{4}.\d{2}.\d{2}`
- rates in `{0, 10, 12.5}`
- OCR confidence threshold
- short / truncated descriptions
- missing economy or annex-part links
- soft checks on scope tokens (`Ex`, `Aircraft`, `Pharma`)
- PDF prose rate vs OCR’d heading-table rate (e.g. Argentina 10% ↔ `9903.05.22`)

See `output/06_qc_report.json`.

### Vector-database prep

Suggested chunking for downstream retrieval:

- one chunk per HTSUS exemption row (code + description + scope + annex/part)
- one chunk per economy action (rate + annex clause + linked part IDs)
- metadata filters: `economy`, `annex`, `part`, `htsus`, `fr_page`, `confidence`
- embed descriptions for semantic search; keep codes as keyword/metadata filters
- keep `needs_manual_review` out of clean indexes until resolved

---

## Tools

| Layer | Tool |
|-------|------|
| PDF text + render | PyMuPDF (`pymupdf`) |
| OCR | Tesseract (`tsv` for geometry; `psm 6` for block tables) |
| Validation | `pipeline/validate.py` |
| Optional discovery | [Federal Register API](https://www.federalregister.gov/developers/documentation/api/v1) |
| Optional cross-check | FR `full_text_xml_url` + `lxml` |

---

## Run

```bash
# macOS: brew install tesseract
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# PDF-only:
python -m pipeline --skip-fetch

# PDF plus optional XML agreement report:
python -m pipeline --skip-fetch --with-xml-crosscheck
```

Requirements: Python 3.11+, Tesseract on `PATH`.

Place the source PDF at `docs/2026-15181.pdf` (not in git; ~24MB). From [govinfo](https://www.govinfo.gov/content/pkg/FR-2026-07-28/pdf/2026-15181.pdf) or the Federal Register document page. Optional XML for `--with-xml-crosscheck` can sit at `docs/2026-15181.xml`. Page renders are written under `docs/sample_pages/` when the pipeline runs.

---

## Next steps

This sample uses a local, reproducible stack (PyMuPDF + Tesseract) on a few pages. Scaling to full documents (and a 10–15 PDF corpus) leaves room for stronger backends behind the same schema, join, and QC contract.

### Coverage
- Auto-detect annex / image-table page ranges instead of a fixed page list in `config.py`
- Run all Annex I/II parts and remaining Chapter 99 heading pages
- Export CSV / Parquet alongside JSON for analytics loads
- Chunk + metadata pack for vector-database ingestion (see above)

### Stronger extraction backends
Swap or cascade OCR providers without changing downstream validation/join:

| Backend | Fit |
|---------|-----|
| **AWS Textract** (`AnalyzeDocument` / tables) | Dense FR-style tables, cell geometry, multipage jobs |
| **Google Document AI** / **Azure Document Intelligence** | Alternative table models; useful for A/B on hard pages |
| **Multimodal / vision models** | Secondary pass on flagged rows (reading-order repair, footnote attachment, low-confidence cells) |
| **Specialized PDF tools** | Born-digital text PDFs where a text layer already exists |

Suggested routing: text layer when reliable → Textract (or similar) for image tables → vision model only on `needs_manual_review` rows.

### Quality at volume
- Hold-out page audits (stratified by annex part and table density)
- Numeric / HTSUS cross-checks against known formats and cross-page continuity
- Optional human review queue (e.g. Mechanical Turk or in-house) fed from `06_qc_report.json`
- When FR or govinfo XML/HTML exists for a document, keep using it as a prose cross-check

### Pipeline hardening
- Idempotent per-document runs with cached page renders and OCR responses
- Cost/latency logging per page class (text vs image table vs scan)
- Stable record IDs: `{document_id}:{fr_page}:{htsus_subheading}` (or equivalent)

---

## Layout

```text
pipeline/
  sources.py      # FR API + source strategy (PDF primary)
  prose.py        # PDF text determinations (+ optional XML cross-check)
  ocr_tables.py   # page render + Tesseract table extract
  validate.py     # QC flags + review queue
  join.py         # relational model
  __main__.py     # CLI
docs/
  2026-15181.pdf
output/           # generated artifacts
```
