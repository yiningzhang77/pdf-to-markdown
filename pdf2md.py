#!/usr/bin/env python3
"""Local, page-preserving PDF to Markdown. No network or AI service calls."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import tempfile
from collections import OrderedDict

import pymupdf as fitz

VERSION = "0.1.0"
NOTICE = ("Machine extraction, not proofread. The original PDF is authoritative. "
          "Physical PDF page numbers can differ from printed labels. "
          "Reading order, tables, equations and diagrams may require visual review.")
PAGE_HEADING = re.compile(r"^## PDF page (\d+)$", re.M)
LIGATURES = str.maketrans({"ﬀ":"ff","ﬁ":"fi","ﬂ":"fl","ﬃ":"ffi","ﬄ":"ffl"})


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8", newline="\n")


def page_metrics(page, raw):
    words = len(page.get_text("words"))
    letters = sum(c.isalpha() for c in raw)
    replacements = raw.count("\ufffd")
    area = max(1, page.rect.get_area())
    coverage = min(1.0, sum((fitz.Rect(i["bbox"]) & page.rect).get_area()
                            for i in page.get_image_info()) / area)
    blocks = len(page.get_text("blocks"))
    flags = []
    if words < 30: flags.append("sparse-native-text")
    if replacements: flags.append("replacement-characters")
    if coverage >= .5: flags.append("image-heavy")
    if blocks > 40: flags.append("complex-layout")
    if page.get_drawings(): flags.append("vector-graphics")
    usable = letters >= 100 and replacements <= max(2, letters * .01)
    return dict(native_words=words, native_letters=letters,
                replacement_chars=replacements, image_coverage_approx=round(coverage, 3),
                native_text_usable_heuristic=usable, native_blocks=blocks, flags=flags)


def blank_page(page):
    pix = page.get_pixmap(matrix=fitz.Matrix(.5, .5), colorspace=fitz.csGRAY, alpha=False)
    # Heuristic; near-white pages may still contain faint marks.
    return sum(x < 160 for x in pix.samples) / max(1, len(pix.samples)) < .0008


def ocr(page, args, stage):
    if not shutil.which(args.tesseract):
        raise RuntimeError("OCR is needed but Tesseract was not found. Install it, or supply --tesseract PATH. No incomplete output was published.")
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        image = Path(tmp) / "page.png"
        page.get_pixmap(dpi=args.dpi, alpha=False).save(image)
        result = subprocess.run([args.tesseract, str(image), "stdout", "-l", args.lang,
                                 "--psm", str(args.psm), "tsv"],
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=args.ocr_timeout, check=False)
        if result.returncode:
            raise RuntimeError(f"Tesseract failed on PDF page {page.number+1}: {result.stderr.strip()[:500]}")
    rows = csv.DictReader(io.StringIO(result.stdout), delimiter="\t")
    blocks = OrderedDict()
    confidence = []
    for row in rows:
        word = row.get("text", "").strip()
        if not word:
            continue
        conf = float(row["conf"])
        if conf < 0: continue
        confidence.append(conf)
        blocks.setdefault((row["block_num"], row["par_num"]), OrderedDict()).setdefault(
            row["line_num"], []).append(word)
    body = "\n\n".join("\n".join(" ".join(ws) for ws in lines.values())
                       for lines in blocks.values())
    med = round(statistics.median(confidence), 2) if confidence else None
    low = round(sum(c < 60 for c in confidence) / len(confidence), 3) if confidence else None
    return body, dict(words=len(confidence), median_confidence=med,
                      low_confidence_fraction=low, paragraphs=len(blocks))


def convert(source, out, args):
    source = source.resolve(strict=True)
    out = out.resolve()
    if not source.is_file() or source.suffix.lower() != ".pdf":
        raise ValueError("Input must be one local PDF file.")
    if out.exists():
        raise FileExistsError(f"Output already exists: {out}. Choose a new directory; existing reviews are never overwritten.")
    sha = digest(source)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".pdf2md-", dir=out.parent) as tmp:
        stage = Path(tmp) / "result"
        stage.mkdir()
        records, sections = [], []
        with fitz.open(source) as doc:
            if doc.needs_pass or not len(doc):
                raise ValueError("Encrypted or empty PDF. Supply an authorized unlocked copy.")
            total = len(doc)
            for n, page in enumerate(doc, 1):
                raw = page.get_text("text", sort=True)
                metrics = page_metrics(page, raw)
                flags = metrics["flags"]
                image_heavy = metrics["image_coverage_approx"] >= .5
                blank = not raw.strip() and blank_page(page)
                method = "native"
                ocr_stats = None
                if blank:
                    raw, method = "<!-- Blank or nearly blank page; verify original. -->", "blank"
                    flags.append("blank-heuristic")
                elif args.mode == "ocr" or (args.mode == "auto" and
                     (not raw.strip() or (image_heavy and not metrics["native_text_usable_heuristic"]))):
                    raw, ocr_stats = ocr(page, args, stage)
                    method = "ocr"
                    if not raw.strip():
                        flags.append("no-ocr-text")
                        raw = "<!-- OCR yielded no text; inspect original page. -->"
                    if ocr_stats["median_confidence"] is not None and ocr_stats["median_confidence"] < 90:
                        flags.append("low-ocr-median-confidence")
                    if ocr_stats["low_confidence_fraction"] is not None and ocr_stats["low_confidence_fraction"] > .15:
                        flags.append("many-low-confidence-words")
                elif not raw.strip():
                    raw = "<!-- No native text; inspect original page or rerun with OCR. -->"
                    flags.append("no-native-text")
                if image_heavy and method == "native":
                    flags.append("possible-mixed-layout-review")
                if method == "native" and not metrics["native_text_usable_heuristic"] and not blank:
                    flags.append("native-text-review")
                raw = raw.translate(LIGATURES).replace("\x00", "").rstrip()
                # Prevent PDF text being mistaken for generated page boundaries.
                raw = PAGE_HEADING.sub(r"\\## PDF page \1", raw)
                label = page.get_label() or None
                label_display = json.dumps(label, ensure_ascii=False) if label else "not supplied"
                visual = None
                if args.images == "all" or (args.images == "flagged" and flags):
                    visual = f"visuals/p{n:04d}.png"
                    (stage / visual).parent.mkdir(exist_ok=True)
                    page.get_pixmap(dpi=125, alpha=False).save(stage / visual)
                section = (f"## PDF page {n}\n\nPhysical page: {n} · PDF label: {label_display} · Method: {method}\n\n"
                           f"<!-- Review flags: {', '.join(flags) or 'none by heuristic'} -->\n\n")
                if visual:
                    section += f"![Original PDF page {n}]({visual})\n\n"
                section += raw + "\n\n"
                sections.append(section)
                first = (n-1)//args.chunk_size*args.chunk_size+1
                end = min(first+args.chunk_size-1,total)
                records.append(dict(page=n, pdf_label=label, method=method,
                    chunk=f"pages/p{first:04d}-p{end:04d}.md", visual=visual,
                    extracted_chars=len(raw), ocr=ocr_stats, **metrics))
                print(f"Page {n}/{total}: {method}; {len(flags)} flag(s)", flush=True)
        if digest(source) != sha:
            raise ValueError("Source changed during extraction.")
        header = f"# {source.stem}\n\n> {NOTICE}\n\nSource SHA-256: {sha}\n\nPhysical PDF pages: {total}\n\n"
        for i in range(0, total, args.chunk_size):
            chunk = records[i]["chunk"]
            text = header + "".join(sections[i:i+args.chunk_size])
            # Chunk files live one directory deeper; adjust relative figure links.
            text = re.sub(r"(!\[Original PDF page \d+\]\()visuals/", r"\1../visuals/", text)
            write(stage / chunk, text)
            found = [int(v) for v in PAGE_HEADING.findall(text)]
            if found != list(range(i+1,min(i+args.chunk_size,total)+1)):
                raise RuntimeError(f"Chunk coverage mismatch: {chunk}")
        merged = header + "".join(sections)
        write(stage/"book.md", merged)
        if [int(v) for v in PAGE_HEADING.findall((stage/"book.md").read_text(encoding="utf-8"))] != list(range(1,total+1)):
            raise RuntimeError("Missing or duplicate physical page markers.")
        if [r["page"] for r in records] != list(range(1,total+1)):
            raise RuntimeError("Page record coverage mismatch.")
        counts = {m:sum(r["method"]==m for r in records) for m in ("native","ocr","blank")}
        report = dict(version=VERSION, source_name=source.name, source_sha256=sha,
            page_count=total, coverage_verified=True, proofread=False, counts=counts,
            flagged_count=sum(bool(r["flags"]) for r in records), engine_version=fitz.VersionBind,
            options=dict(mode=args.mode,dpi=args.dpi,psm=args.psm,lang=args.lang,chunk_size=args.chunk_size,images=args.images),
            pages=records)
        write(stage/"quality-summary.json", json.dumps(report,ensure_ascii=False,indent=2)+"\n")
        csvbuf = io.StringIO()
        fields = ["page","pdf_label","method","chunk","visual","flags"]
        w = csv.DictWriter(csvbuf,fieldnames=fields)
        w.writeheader()
        for r in records:
            w.writerow({k:("; ".join(r[k]) if k=="flags" else r[k]) for k in fields})
        write(stage/"page-map.csv",csvbuf.getvalue())
        lines = [f"# {source.stem} — Page index","",NOTICE,"",
                 f"Physical page coverage: {total}/{total}. Native: {counts['native']}; OCR: {counts['ocr']}; blank: {counts['blank']}. Flagged: {report['flagged_count']}.",
                 "", "[Complete Markdown](book.md) · [Quality report](quality-summary.json) · [Page map](page-map.csv)",
                 "", "## Chunks",""]
        lines += [f"- [{r['page']}–{min(r['page']+args.chunk_size-1,total)}]({r['chunk']})" for r in records[::args.chunk_size]]
        lines += ["","## Review queue","","Flags and OCR confidence are heuristics, not measured accuracy. Unflagged pages are not certified correct.",""]
        lines += [f"- [Page {r['page']}]({r['chunk']}#pdf-page-{r['page']}): {', '.join(r['flags'])}" for r in records if r["flags"]]
        write(stage/"index.md","\n".join(lines)+"\n")
        if out.exists():
            raise FileExistsError("Output appeared during extraction; refusing overwrite.")
        stage.rename(out)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, help="Local PDF")
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    parser.add_argument("--mode", choices=("auto","native","ocr"), default="auto")
    parser.add_argument("--lang", default="eng", help="Installed Tesseract language(s), e.g. eng+chi_sim")
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--psm", type=int, default=3)
    parser.add_argument("--ocr-timeout", type=int, default=180)
    parser.add_argument("--tesseract", default="tesseract", help="Executable name or absolute path")
    parser.add_argument("--chunk-size", type=int, default=10)
    parser.add_argument("--images", choices=("none","flagged","all"), default="flagged")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    if not 72 <= args.dpi <= 600 or not 1 <= args.chunk_size <= 1000 or not 0 <= args.psm <= 13 or args.ocr_timeout < 1:
        parser.error("Invalid DPI, PSM, chunk size or timeout.")
    try:
        report = convert(args.pdf, args.out, args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        parser.exit(1, f"Error: {e}\n")
    print(f"Validated {report['page_count']}/{report['page_count']} page records. Review {report['flagged_count']} flagged pages. Output: {args.out.resolve()}")

if __name__ == "__main__":
    main()
