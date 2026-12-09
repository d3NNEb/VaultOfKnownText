"""Tests for local document text extraction."""
from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from docx import Document as WordDocument

from backend.ingestion.extractors import (
    ExtractionError,
    extract_document,
)


class ExtractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_txt_preserves_paragraphs_and_removes_blank_noise(self) -> None:
        result = extract_document(self.write("notes.txt", "First paragraph.\n\n  Second   paragraph.  "))
        self.assertEqual([block.text for block in result.blocks], ["First paragraph.", "Second paragraph."])
        self.assertEqual(result.title, "notes")

    def test_markdown_tracks_nearest_heading(self) -> None:
        result = extract_document(self.write("guide.md", "# Setup\n\nInstall the app.\n\n## Run\n\nStart it."))
        self.assertEqual(result.blocks[0].heading, "Setup")
        self.assertEqual(result.blocks[1].heading, "Run")

    def test_html_ignores_scripts_and_tracks_heading_and_title(self) -> None:
        html = "<html><head><title>Manual</title><script>secret()</script></head><body><h1>Safety</h1><p>Keep it dry.</p></body></html>"
        result = extract_document(self.write("manual.html", html))
        self.assertEqual(result.title, "Manual")
        self.assertEqual(result.blocks[0].heading, "Safety")
        self.assertNotIn("secret", result.text)

    def test_rtf_extracts_plain_text(self) -> None:
        result = extract_document(self.write("memo.rtf", r"{\rtf1\ansi First line.\par Second \b bold\b0 line.}"))
        self.assertIn("First line.", result.text)
        self.assertIn("bold", result.text)

    def test_docx_extracts_paragraphs_headings_and_tables(self) -> None:
        path = self.root / "report.docx"
        document = WordDocument()
        document.add_heading("Results", level=1)
        document.add_paragraph("The test passed.")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Metric"
        table.cell(0, 1).text = "Value"
        document.save(path)
        result = extract_document(path)
        self.assertEqual(result.blocks[0].heading, "Results")
        self.assertIn("The test passed.", result.text)
        self.assertIn("Metric | Value", result.text)

    def test_pdf_retains_one_based_page_numbers(self) -> None:
        class FakePage:
            def __init__(self, text: str) -> None:
                self.value = text

            def extract_text(self) -> str:
                return self.value

        fake_reader = SimpleNamespace(is_encrypted=False, pages=[FakePage("Page one text"), FakePage("Page two text")])
        with patch("backend.ingestion.extractors.PdfReader", return_value=fake_reader):
            result = extract_document(self.write("sample.pdf", "fixture"))
        self.assertEqual([block.page_number for block in result.blocks], [1, 2])

    def test_epub_reads_content_in_spine_order(self) -> None:
        path = self.root / "book.epub"
        container = """<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>"""
        opf = """<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>Test Book</dc:title></metadata><manifest><item id="one" href="one.xhtml" media-type="application/xhtml+xml"/><item id="two" href="two.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="two"/><itemref idref="one"/></spine></package>"""
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("META-INF/container.xml", container)
            archive.writestr("OEBPS/content.opf", opf)
            archive.writestr("OEBPS/one.xhtml", "<html><body><p>First chapter.</p></body></html>")
            archive.writestr("OEBPS/two.xhtml", "<html><body><h1>Second</h1><p>Second chapter.</p></body></html>")
        result = extract_document(path)
        self.assertEqual(result.title, "Test Book")
        self.assertEqual(result.blocks[0].chapter, "Second")
        self.assertEqual(result.blocks[0].text, "Second chapter.")
        self.assertEqual(result.blocks[1].chapter, "one")

    def test_unsupported_extension_is_rejected(self) -> None:
        with self.assertRaisesRegex(ExtractionError, "Unsupported"):
            extract_document(self.write("archive.zip", "not a document"))

    def test_missing_file_is_rejected(self) -> None:
        with self.assertRaisesRegex(ExtractionError, "does not exist"):
            extract_document(self.root / "missing.txt")

    def test_scanned_or_empty_pdf_reports_ocr_limitation(self) -> None:
        fake_reader = SimpleNamespace(is_encrypted=False, pages=[SimpleNamespace(extract_text=lambda: "")])
        with patch("backend.ingestion.extractors.PdfReader", return_value=fake_reader):
            with self.assertRaisesRegex(ExtractionError, "scanned"):
                extract_document(self.write("scan.pdf", "fixture"))


if __name__ == "__main__":
    unittest.main()
