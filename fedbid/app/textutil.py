"""Text helpers: HTML to text and text extraction from attachments."""
from __future__ import annotations

import html
import io
import logging
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path

log = logging.getLogger(__name__)

MAX_TEXT_CHARS = 200_000


class _TextExtractor(HTMLParser):
    BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        if tag in {"script", "style"}:
            self._skip += 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append("\t")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self._skip:
            self._skip -= 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    """Convert an HTML fragment to readable plain text."""
    if not raw:
        return ""
    if "<" not in raw:
        return normalize_ws(html.unescape(raw))
    parser = _TextExtractor()
    parser.feed(raw)
    parser.close()
    return normalize_ws("".join(parser.parts))


def normalize_ws(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_TEXT_CHARS]


def extract_text_from_bytes(name: str, data: bytes) -> str:
    """Best-effort text from PDF, DOCX, XLSX, HTML or plain-text attachments."""
    suffix = Path(name).suffix.lower()
    try:
        if suffix == ".pdf" or data[:5] == b"%PDF-":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            pages = []
            for page in reader.pages[:60]:
                pages.append(page.extract_text() or "")
            return normalize_ws("\n".join(pages))
        if suffix in {".docx", ".xlsx"} or data[:2] == b"PK":
            return _office_xml_text(data)
        if suffix in {".htm", ".html"}:
            return html_to_text(data.decode("utf-8", errors="replace"))
        if suffix in {".txt", ".csv", ".md", ""}:
            return normalize_ws(data.decode("utf-8", errors="replace"))
    except Exception as exc:  # corrupt or unsupported file: keep going
        log.warning("Could not extract text from %s: %s", name, exc)
    return ""


def _office_xml_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        targets = [n for n in names if n == "word/document.xml"]
        targets += [n for n in names if n == "xl/sharedStrings.xml"]
        targets += [n for n in names if n.startswith("xl/worksheets/sheet")][:10]
        chunks = []
        for name in targets:
            xml = zf.read(name).decode("utf-8", errors="replace")
            xml = re.sub(r"</w:p>|</row>", "\n", xml)
            xml = re.sub(r"</w:tc>|</c>", "\t", xml)
            chunks.append(re.sub(r"<[^>]+>", "", xml))
        return normalize_ws(html.unescape("\n".join(chunks)))
