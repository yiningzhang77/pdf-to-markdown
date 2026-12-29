import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf as fitz

CLI = Path(__file__).resolve().parents[1] / "pdf2md.py"
TEXT = "The quick brown fox jumps over the lazy dog. Physical page markers preserve evidence for reading and review. This document was generated locally for a synthetic test."


class ConverterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "source with spaces.pdf"
        self.out = self.root / "converted"
        doc = fitz.open()
        p = doc.new_page()
        p.insert_text((60, 70), "Synthetic native text page", fontsize=15)
        p.insert_textbox(fitz.Rect(60,100,540,650), TEXT, fontsize=13)
        doc.new_page()
        doc.set_page_labels([{"startpage":0,"prefix":"TEST-","style":"D","firstpagenum":1}])
        doc.save(self.source)
        doc.close()

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *extra, success=True):
        p = subprocess.run([sys.executable, str(CLI), str(self.source), "--out", str(self.out), *extra],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode == 0, success, p.stdout+p.stderr)
        return p

    def report(self):
        return json.loads((self.out/"quality-summary.json").read_text(encoding="utf-8"))

    def test_native_coverage_and_no_overwrite(self):
        import hashlib
        before = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.run_cli("--mode","native","--chunk-size","1","--images","all")
        r = self.report()
        self.assertTrue(r["coverage_verified"])
        self.assertFalse(r["proofread"])
        self.assertEqual(r["counts"], {"native":1,"ocr":0,"blank":1})
        self.assertEqual(r["source_sha256"],before)
        self.assertEqual(r["pages"][0]["pdf_label"],"TEST-1")
        book = (self.out/"book.md").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^## PDF page (\d+)$",book,re.M),["1","2"])
        self.assertIn("Synthetic native text page",book)
        self.assertTrue((self.out/"visuals/p0001.png").is_file())
        self.assertIn("../visuals/p0001.png",(self.out/"pages/p0001-p0001.md").read_text(encoding="utf-8"))
        self.run_cli(success=False)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(),before)
        self.assertEqual((self.out/"book.md").read_text(encoding="utf-8"),book)

    def make_scan(self):
        with fitz.open(self.source) as original:
            pix = original[0].get_pixmap(dpi=200)
        doc = fitz.open()
        p = doc.new_page()
        p.insert_image(p.rect,stream=pix.tobytes("png"))
        p = doc.new_page()
        p.insert_textbox(fitz.Rect(60,70,540,650),TEXT,fontsize=13)
        self.source = self.root / "synthetic mixed.pdf"
        doc.save(self.source)
        doc.close()

    def test_required_ocr_missing_fails_without_publish(self):
        self.make_scan()
        self.run_cli("--tesseract",str(self.root/"missing-tesseract"),success=False)
        self.assertFalse(self.out.exists())

    def test_native_mode_flags_scan(self):
        self.make_scan()
        self.run_cli("--mode","native")
        self.assertIn("no-native-text",self.report()["pages"][0]["flags"])

    @unittest.skipUnless(shutil.which("tesseract"),"Tesseract is not installed")
    def test_mixed_real_ocr(self):
        self.make_scan()
        self.run_cli("--mode","auto","--images","none")
        r = self.report()
        self.assertEqual([p["method"] for p in r["pages"]],["ocr","native"])
        self.assertGreater(r["pages"][0]["ocr"]["words"],5)
        self.assertIn("Synthetic native text page",(self.out/"book.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
