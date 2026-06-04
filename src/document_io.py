"""Document extraction helpers for PDF/TXT/DOCX/EPUB."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import html

import fitz  # PyMuPDF
from bs4 import BeautifulSoup
from docx import Document
from ebooklib import epub, ITEM_DOCUMENT


SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".md", ".docx", ".epub"}


@dataclass
class LoadedDocument:
    path: Path
    extension: str
    title: str
    text: str
    html_text: str = ""
    page_texts: list[str] | None = None


def load_document_text(path: str | Path) -> LoadedDocument:
    """Extract document text for full translation/summary and non-PDF reading."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"暂不支持的文件格式：{ext}")
    if ext == ".pdf":
        page_texts: list[str] = []
        with fitz.open(str(p)) as doc:
            for page in doc:
                page_texts.append(page.get_text("text").strip())
        text = "\n\n".join(t for t in page_texts if t)
        return LoadedDocument(path=p, extension=ext, title=p.name, text=text, page_texts=page_texts)
    if ext in {".txt", ".md"}:
        text = _read_text_file(p)
        return LoadedDocument(path=p, extension=ext, title=p.name, text=text, html_text=_plain_to_html(text))
    if ext == ".docx":
        return _load_docx(p)
    if ext == ".epub":
        return _load_epub(p)
    raise ValueError(f"暂不支持的文件格式：{ext}")


def _read_text_file(path: Path) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(errors="ignore")


def _plain_to_html(text: str) -> str:
    escaped = html.escape(text).replace("\n", "<br>")
    return f"<div style='font-size:14px; line-height:1.7;'>{escaped}</div>"


def _load_docx(path: Path) -> LoadedDocument:
    doc = Document(str(path))
    parts: list[str] = []
    html_parts: list[str] = []
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            html_parts.append("<br>")
            continue
        parts.append(text)
        style_name = (para.style.name if para.style else "").lower()
        escaped = html.escape(text)
        if "heading" in style_name or "标题" in style_name:
            html_parts.append(f"<h3 style='color:#24405f;'>{escaped}</h3>")
        else:
            html_parts.append(f"<p style='line-height:1.7; margin:8px 0;'>{escaped}</p>")
    for table in doc.tables:
        rows = []
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            rows.append("\t".join(cells))
        if rows:
            table_text = "\n".join(rows)
            parts.append(table_text)
            html_parts.append("<pre style='background:#f5f7fa; padding:10px; border-radius:8px;'>" + html.escape(table_text) + "</pre>")
    text = "\n\n".join(parts)
    html_text = "<div style='font-size:14px;'>" + "\n".join(html_parts) + "</div>"
    return LoadedDocument(path=path, extension=".docx", title=path.name, text=text, html_text=html_text)


def _load_epub(path: Path) -> LoadedDocument:
    book = epub.read_epub(str(path))
    parts: list[str] = []
    html_parts: list[str] = []
    for item in book.get_items_of_type(ITEM_DOCUMENT):
        raw = item.get_content()
        soup = BeautifulSoup(raw, "html.parser")
        text = soup.get_text("\n", strip=True)
        if text:
            parts.append(text)
            html_parts.append("<section style='margin-bottom:18px;'>" + str(soup.body or soup) + "</section>")
    text = "\n\n".join(parts)
    html_text = "<div style='font-size:14px; line-height:1.7;'>" + "\n".join(html_parts) + "</div>"
    return LoadedDocument(path=path, extension=".epub", title=path.name, text=text, html_text=html_text)


def save_text(path: str | Path, content: str) -> None:
    """Save generated text as TXT/Markdown or a simple DOCX document."""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".docx":
        doc = Document()
        for block in content.split("\n\n"):
            block = block.strip()
            if block:
                doc.add_paragraph(block)
        doc.save(str(p))
        return
    p.write_text(content, encoding="utf-8")
