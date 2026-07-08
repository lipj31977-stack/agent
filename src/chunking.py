from __future__ import annotations

import re
from dataclasses import dataclass

from .loaders import LoadedSection


@dataclass(frozen=True)
class TextChunk:
    text: str
    page: int
    chunk_index: int
    heading: str = ""


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _split_long_text(text: str, *, chunk_size: int, chunk_overlap: int) -> list[str]:
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunk_text = text[start:end].strip()
        if chunk_text:
            chunks.append(chunk_text)
        if end >= len(text):
            break
        start = max(0, end - chunk_overlap)
    return chunks


def _split_by_paragraphs(text: str, *, chunk_size: int, chunk_overlap: int) -> list[str]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if not paragraphs:
        return []

    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(paragraph) > chunk_size:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(
                _split_long_text(
                    paragraph,
                    chunk_size=chunk_size,
                    chunk_overlap=chunk_overlap,
                )
            )
            continue

        candidate = paragraph if not current else f"{current}\n\n{paragraph}"
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = paragraph

    if current:
        chunks.append(current)
    return chunks


def _with_heading(text: str, heading: str) -> str:
    if not heading:
        return text
    if text.startswith(heading):
        return text
    return f"{heading}\n\n{text}"


def split_sections(
    sections: list[LoadedSection],
    *,
    chunk_size: int,
    chunk_overlap: int,
) -> list[TextChunk]:
    if chunk_size <= 0:
        raise ValueError("chunk_size 必须大于 0。")
    if chunk_overlap < 0:
        raise ValueError("chunk_overlap 不能小于 0。")
    if chunk_overlap >= chunk_size:
        chunk_overlap = max(0, chunk_size // 5)

    chunks: list[TextChunk] = []
    for section in sections:
        text = normalize_text(section.text)
        if not text:
            continue

        for chunk_text in _split_by_paragraphs(
            text,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        ):
            chunks.append(
                TextChunk(
                    text=_with_heading(chunk_text, section.heading),
                    page=section.page,
                    chunk_index=len(chunks),
                    heading=section.heading,
                )
            )

    if not chunks:
        raise ValueError("文档解析后没有可入库的文本片段。")
    return chunks
