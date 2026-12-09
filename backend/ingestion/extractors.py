"""Local text extraction for supported document formats.

Extractors never modify source files and never perform network access. Each
returned block retains the best available source-location metadata.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET

from docx import Document as WordDocument
from pypdf import PdfReader
from striprtf.striprtf import rtf_to_text


SUPPORTED_EXTENSIONS = frozenset({
    ".txt", ".md", ".markdown", ".html", ".htm", ".epub",
    ".pdf", ".docx", ".rtf",
})
_BLOCK_TAGS = frozenset({
    "address", "article", "blockquote", "dd", "div", "dt", "figcaption",
    "h1", "h2", "h3", "h4", "h5", "h6", "li", "p", "pre", "section",
    "td", "th", "tr",
})
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_SPACE_RE = re.compile(r"[ \t\f\v]+")
_BLANK_RE = re.compile(r"\n\s*\n+")


class ExtractionError(RuntimeError):
    """A supported file could not be converted into usable text."""


@dataclass(frozen=True)
class ExtractedBlock:
    text: str
    heading: str | None = None
    page_number: int | None = None
    chapter: str | None = None


@dataclass(frozen=True)
class ExtractedDocument:
    source_path: Path
    title: str
    blocks: tuple[ExtractedBlock, ...]
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n\n".join(block.text for block in self.blocks)


def _clean_text(value: str) -> str:
    value = value.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(_SPACE_RE.sub(" ", line).strip() for line in value.split("\n")).strip()


def _blocks_from_text(value: str, *, markdown: bool = False) -> tuple[ExtractedBlock, ...]:
    value = _clean_text(value)
    if not value:
        return ()
    result: list[ExtractedBlock] = []
    heading: str | None = None
    for paragraph in _BLANK_RE.split(value):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if markdown:
            match = re.match(r"^#{1,6}\s+(.+?)\s*#*\s*$", paragraph)
            if match:
                heading = match.group(1).strip()
                continue
        result.append(ExtractedBlock(text=paragraph, heading=heading))
    return tuple(result)


class _HTMLTextParser(HTMLParser):
    """Extract visible block text while tracking document headings and title."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[ExtractedBlock] = []
        self.title = ""
        self.heading: str | None = None
        self._capture_tag: str | None = None
        self._buffer: list[str] = []
        self._ignored_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "svg"}:
            self._ignored_depth += 1
            return
        if self._ignored_depth:
            return
        if tag == "title":
            self._in_title = True
        if tag in _BLOCK_TAGS:
            self._flush()
            self._capture_tag = tag
        elif tag == "br":
            self._buffer.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "svg"} and self._ignored_depth:
            self._ignored_depth -= 1
            return
        if self._ignored_depth:
            return
        if tag == "title":
            self._in_title = False
        if tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._ignored_depth:
            return
        if self._in_title:
            self.title += data
        if self._capture_tag:
            self._buffer.append(data)

    def _flush(self) -> None:
        text = _clean_text(" ".join(self._buffer))
        if text:
            if self._capture_tag in _HEADING_TAGS:
                self.heading = text
            else:
                self.blocks.append(ExtractedBlock(text=text, heading=self.heading))
        self._buffer.clear()
        self._capture_tag = None


def _extract_html(value: str) -> tuple[str, tuple[ExtractedBlock, ...]]:
    parser = _HTMLTextParser()
    try:
        parser.feed(value)
        parser.close()
        parser._flush()
    except Exception as exc:
        raise ExtractionError(f"Could not parse HTML content: {exc}") from exc
    return _clean_text(parser.title), tuple(parser.blocks)


def _extract_pdf(path: Path) -> tuple[ExtractedBlock, ...]:
    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted:
            try:
                if reader.decrypt("") == 0:
                    raise ExtractionError("Encrypted PDF requires a password; password-protected PDFs are not supported.")
            except ExtractionError:
                raise
            except Exception as exc:
                raise ExtractionError("Encrypted PDF requires a password; password-protected PDFs are not supported.") from exc
        blocks: list[ExtractedBlock] = []
        for page_number, page in enumerate(reader.pages, start=1):
            text = _clean_text(page.extract_text() or "")
            for block in _blocks_from_text(text):
                blocks.append(ExtractedBlock(block.text, page_number=page_number))
        if not blocks:
            raise ExtractionError("No selectable text was found in this PDF. It may be scanned and require OCR.")
        return tuple(blocks)
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(f"Could not extract PDF text: {exc}") from exc


def _extract_docx(path: Path) -> tuple[ExtractedBlock, ...]:
    try:
        document = WordDocument(str(path))
        blocks: list[ExtractedBlock] = []
        heading: str | None = None
        for paragraph in document.paragraphs:
            text = _clean_text(paragraph.text)
            if not text:
                continue
            style_name = getattr(paragraph.style, "name", "") or ""
            if style_name.lower().startswith("heading"):
                heading = text
            else:
                blocks.append(ExtractedBlock(text=text, heading=heading))
        for table in document.tables:
            for row in table.rows:
                cells = [_clean_text(cell.text) for cell in row.cells]
                line = " | ".join(cell for cell in cells if cell)
                if line:
                    blocks.append(ExtractedBlock(text=line, heading=heading))
        if not blocks:
            raise ExtractionError("The DOCX file contains no extractable paragraph or table text.")
        return tuple(blocks)
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(f"Could not extract DOCX text: {exc}") from exc


def _extract_epub(path: Path) -> tuple[str, tuple[ExtractedBlock, ...]]:
    container_ns = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
    opf_ns = {"o": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            container = ET.fromstring(archive.read("META-INF/container.xml"))
            rootfile = container.find(".//c:rootfile", container_ns)
            if rootfile is None or not rootfile.get("full-path"):
                raise ExtractionError("EPUB package document was not found.")
            opf_path = rootfile.get("full-path")
            package = ET.fromstring(archive.read(opf_path))
            title_node = package.find(".//dc:title", opf_ns)
            title = _clean_text(title_node.text or "") if title_node is not None else ""
            manifest: dict[str, str] = {}
            for item in package.findall(".//o:manifest/o:item", opf_ns):
                item_id, href = item.get("id"), item.get("href")
                media_type = item.get("media-type", "")
                if item_id and href and ("html" in media_type or href.lower().endswith((".xhtml", ".html", ".htm"))):
                    manifest[item_id] = posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), href))
            blocks: list[ExtractedBlock] = []
            spine = package.find(".//o:spine", opf_ns)
            if spine is None:
                raise ExtractionError("EPUB reading order (spine) is missing.")
            for itemref in spine.findall("o:itemref", opf_ns):
                item_path = manifest.get(itemref.get("idref", ""))
                if not item_path or item_path not in names:
                    continue
                html = archive.read(item_path).decode("utf-8", errors="replace")
                chapter_title, chapter_blocks = _extract_html(html)
                # EPUB XHTML often has no <title>; use its first extracted
                # heading as the chapter title before falling back to filename.
                first_heading = next(
                    (block.heading for block in chapter_blocks if block.heading),
                    None,
                )
                chapter = chapter_title or first_heading or Path(item_path).stem
                blocks.extend(
                    ExtractedBlock(b.text, b.heading, chapter=chapter)
                    for b in chapter_blocks
                )
            if not blocks:
                raise ExtractionError("No readable text was found in the EPUB spine.")
            return title, tuple(blocks)
    except ExtractionError:
        raise
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError) as exc:
        raise ExtractionError(f"Could not read EPUB structure: {exc}") from exc


def extract_document(source_path: str | Path) -> ExtractedDocument:
    """Extract text and source locations from one supported local document."""
    path = Path(source_path).expanduser()
    if not path.exists() or not path.is_file():
        raise ExtractionError(f"Document does not exist or is not a file: {path}")
    extension = path.suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ExtractionError(f"Unsupported document format: {extension or '(no extension)'}")

    try:
        if extension in {".txt", ".md", ".markdown"}:
            raw = path.read_text(encoding="utf-8-sig")
            blocks = _blocks_from_text(raw, markdown=extension in {".md", ".markdown"})
            title = ""
        elif extension in {".html", ".htm"}:
            title, blocks = _extract_html(path.read_text(encoding="utf-8-sig", errors="replace"))
        elif extension == ".rtf":
            raw = path.read_text(encoding="cp1252", errors="replace")
            blocks = _blocks_from_text(rtf_to_text(raw, encoding="cp1252"))
            title = ""
        elif extension == ".pdf":
            blocks = _extract_pdf(path)
            title = ""
        elif extension == ".docx":
            blocks = _extract_docx(path)
            title = ""
        elif extension == ".epub":
            title, blocks = _extract_epub(path)
        else:
            raise ExtractionError(f"No extractor is registered for {extension}.")

        if not blocks:
            raise ExtractionError("No readable text was found in the document.")
        return ExtractedDocument(
            source_path=path.resolve(),
            title=title or path.stem,
            blocks=blocks,
            metadata={"extension": extension},
        )
    except ExtractionError:
        raise
    except (UnicodeError, OSError, zipfile.BadZipFile) as exc:
        raise ExtractionError(f"Could not read {path.name}: {exc}") from exc
