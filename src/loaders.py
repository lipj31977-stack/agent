from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from docx import Document
from pypdf import PdfReader


@dataclass(frozen=True)
class LoadedSection:
    text: str
    page: int
    heading: str = ""


def _read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _load_pdf(path: Path) -> list[LoadedSection]:
    reader = PdfReader(str(path))
    sections: list[LoadedSection] = []
    for index, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        text = text.strip()
        if text:
            sections.append(LoadedSection(text=text, page=index, heading=f"第 {index} 页"))
    if not sections:
        raise ValueError("PDF 没有提取到文本。它可能是扫描件，第一版暂不支持 OCR。")
    return sections


def _load_markdown(text: str) -> list[LoadedSection]:
    sections: list[LoadedSection] = []
    current_heading = ""
    current_lines: list[str] = []

    def flush() -> None:
        content = "\n".join(current_lines).strip()
        if content:
            sections.append(LoadedSection(text=content, page=0, heading=current_heading))

    for line in text.splitlines():
        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if match:
            flush()
            current_heading = match.group(2).strip()
            current_lines = []
        else:
            current_lines.append(line)

    flush()
    if not sections and text.strip():
        return [LoadedSection(text=text.strip(), page=0)]
    return sections


def _load_plain_text(text: str) -> list[LoadedSection]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if not paragraphs:
        return []
    return [LoadedSection(text="\n\n".join(paragraphs), page=0)]


def _load_docx(path: Path) -> list[LoadedSection]:
    document = Document(str(path))
    sections: list[LoadedSection] = []
    current_heading = ""
    current_parts: list[str] = []

    def flush() -> None:
        content = "\n\n".join(current_parts).strip()
        if content:
            sections.append(LoadedSection(text=content, page=0, heading=current_heading))

    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style_name = paragraph.style.name if paragraph.style is not None else ""
        if style_name.lower().startswith("heading"):
            flush()
            current_heading = text
            current_parts = []
        else:
            current_parts.append(text)

    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                current_parts.append(" | ".join(cells))

    flush()
    if not sections:
        raise ValueError("DOCX 没有提取到文本。")
    return sections


def load_document(path: Path) -> list[LoadedSection]:
    extension = path.suffix.lower()
    if extension in {".md", ".txt"}:
        text = _read_text_file(path).strip()
        if not text:
            raise ValueError("文件内容为空。")
        return _load_markdown(text) if extension == ".md" else _load_plain_text(text)
    if extension == ".pdf":
        return _load_pdf(path)
    if extension == ".docx":
        return _load_docx(path)
    raise ValueError(f"暂不支持 {extension} 文件。")
