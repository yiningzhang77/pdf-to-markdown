# PDF → Markdown · page-preserving local converter

A small, agent-friendly extraction tool descended from a native-first PDF reading workflow. Provide one PDF you are authorized to process; get a whole-book Markdown file, page chunks, page mapping, and quality evidence. No model API, account, token or external upload required.

## Give this repo to your Dot / Codex

> Use this repository's AGENTS.md and README to convert my attached PDF into Markdown. Run locally, preserve the original, verify every physical PDF page is present, and give me the output folder/ZIP and any review warnings.

The agent needs access to an execution environment and the PDF. A link alone does not grant filesystem access or permission to install programs. The tool is plain Python; it can run independently of ChatGPT.

## Quick start (Windows, macOS, Linux)

Python 3.11+ and PyMuPDF (pinned in requirements.txt). Clone or download the repository.

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python pdf2md.py "my-book.pdf" --out "outputs/my-book"
```

On Windows you may use `.\.venv\Scripts\python.exe` directly instead of activating the environment. For scan/mixed PDFs, install Tesseract OCR plus the appropriate language data using your platform's normal installation method. See [official Tesseract installation instructions](https://tesseract-ocr.github.io/tessdoc/Installation.html). Check `tesseract --version` and `tesseract --list-langs`. Windows can supply `--tesseract "C:\Program Files\Tesseract-OCR\tesseract.exe"`. Native extraction does not need Tesseract.

## Modes and outputs

- `--mode auto` (default): preserve native text when usable or where it is a short text page; OCR image-heavy pages with weak native text or nonblank pages with no native text. Blank-page detection is heuristic. Mixed pages with some native text may need manual review.
- `--mode native`: native text only, flag missing/weak text; never silently fill it with guesses.
- `--mode ocr`: OCR every nonblank page. `--lang eng+chi_sim`, `--dpi 300`, `--psm 3` are configurable; install required language data first.
- `--images flagged|all|none`: retain rendered source-page evidence (default flagged). `--chunk-size 10` controls page groups.

Every output directory contains:

| File | Purpose |
|---|---|
| book.md | Complete extracted text, with one heading per physical PDF page |
| pages/ | Page chunks for smaller reads |
| index.md | Navigation and automatic review queue |
| page-map.csv | Physical page/label/method/chunk mapping |
| quality-summary.json | SHA-256, extraction settings, page records and confidence/flags |
| visuals/ | Source page images where selected |

Output must be a new directory; existing output is not overwritten. Page labels are PDF metadata and may differ from the printed numbers. Original PDF is unchanged. Page coverage is validated; **not** proof of transcription accuracy. Table layout, multi-column reading order, equations, syntax trees and captions may need manual inspection. This is text extraction/OCR rather than a general layout reconstruction model. Review flagged pages; errors can also occur on unflagged pages.

## GitHub Actions

The included CI workflow generates synthetic PDFs and tests native, blank and OCR cases. `Convert PDF` is a manual workflow intended for your own private copy of this repo: add an authorized PDF under `input/` in a **private** repo (the repo's gitignore excludes PDFs by default; explicitly add only the intended file), then dispatch the workflow with its repository-relative path. If you're converting a sensitive PDF, prefer local mode; Actions stores the result as an artifact for 3 days and no converted files are committed. Do not upload private documents to the public tool repository. The conversion workflow refuses public repositories to avoid accidental disclosure. This repo contains code and synthetic tests only.

## Tests

```bash
python -m unittest discover -s tests -v
```

Native tests run without Tesseract. Real scan/mixed tests run when Tesseract and English data are installed. The project uses PyMuPDF (AGPL/commercial dual license); see the project license and dependency licensing. No claims of OCR correctness beyond the tested cases.
