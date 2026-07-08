from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import metadata_db
from .chunking import split_sections
from .config import get_settings
from .file_utils import get_extension, save_uploaded_payload, sha256_bytes, validate_file_name
from .loaders import load_document
from .qwen_client import embed_texts, generate_answer
from .vector_store import delete_document_vectors, query_vectors, upsert_document_chunks


@dataclass(frozen=True)
class IngestionResult:
    doc_id: str
    file_name: str
    status: str
    message: str
    chunk_count: int = 0


@dataclass(frozen=True)
class ReindexSummary:
    total: int
    succeeded: int
    failed: int
    messages: list[str]


def _index_existing_document(document: dict[str, Any]) -> int:
    doc_id = document["doc_id"]
    file_path = Path(document["file_path"])
    if not file_path.exists():
        raise FileNotFoundError(f"原始文件不存在：{file_path}")

    metadata_db.update_document_status(
        doc_id,
        status="processing",
        error_message="",
    )
    sections = load_document(file_path)
    settings = get_settings()
    chunks = split_sections(
        sections,
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    embeddings = embed_texts([chunk.text for chunk in chunks])
    delete_document_vectors(doc_id)
    upsert_document_chunks(
        doc_id=doc_id,
        file_name=document["original_name"],
        file_type=document["file_type"],
        file_path=file_path,
        chunks=chunks,
        embeddings=embeddings,
    )
    metadata_db.update_document_status(
        doc_id,
        status="indexed",
        chunk_count=len(chunks),
        error_message="",
    )
    return len(chunks)


def ingest_payload(original_name: str, payload: bytes, *, force: bool = False) -> IngestionResult:
    validate_file_name(original_name)
    if not payload:
        raise ValueError("上传文件为空。")

    file_hash = sha256_bytes(payload)
    existing = metadata_db.get_document_by_hash(file_hash)
    if existing and not force:
        return IngestionResult(
            doc_id=existing["doc_id"],
            file_name=existing["original_name"],
            status="duplicate",
            message="该文件已经上传过，已跳过重复入库。",
            chunk_count=existing["chunk_count"],
        )

    doc_id = file_hash
    file_path = save_uploaded_payload(original_name, payload, file_hash)
    file_type = get_extension(original_name).lstrip(".")
    metadata_db.upsert_document(
        doc_id=doc_id,
        original_name=original_name,
        stored_name=file_path.name,
        file_path=file_path,
        file_type=file_type,
        file_size=len(payload),
        file_hash=file_hash,
        status="processing",
    )

    try:
        document = metadata_db.get_document(doc_id)
        if document is None:
            raise RuntimeError("文件元数据写入失败，无法继续入库。")
        chunk_count = _index_existing_document(document)
    except Exception as exc:
        metadata_db.update_document_status(
            doc_id,
            status="failed",
            chunk_count=0,
            error_message=str(exc),
        )
        raise

    metadata_db.update_document_status(
        doc_id,
        status="indexed",
        chunk_count=chunk_count,
        error_message="",
    )
    return IngestionResult(
        doc_id=doc_id,
        file_name=original_name,
        status="indexed",
        message="上传并入库成功。",
        chunk_count=chunk_count,
    )


def delete_document(doc_id: str) -> bool:
    document = metadata_db.delete_document(doc_id)
    if document is None:
        return False
    delete_document_vectors(doc_id)
    file_path = Path(document["file_path"])
    if file_path.exists():
        file_path.unlink()
    return True


def _source_label(metadata: dict) -> str:
    page = metadata.get("page", 0)
    page_label = f"，第 {page} 页" if isinstance(page, int) and page > 0 else ""
    heading = metadata.get("heading", "")
    heading_label = f"，{heading}" if heading else ""
    return (
        f"{metadata.get('file_name', '未知文件')}"
        f"{page_label}{heading_label}，片段 {metadata.get('chunk_index', '-')}"
    )


def reindex_document(doc_id: str) -> IngestionResult:
    document = metadata_db.get_document(doc_id)
    if document is None:
        raise ValueError("未找到该资料。")
    try:
        chunk_count = _index_existing_document(document)
    except Exception as exc:
        metadata_db.update_document_status(
            doc_id,
            status="failed",
            chunk_count=0,
            error_message=str(exc),
        )
        raise
    return IngestionResult(
        doc_id=doc_id,
        file_name=document["original_name"],
        status="indexed",
        message="索引重建成功。",
        chunk_count=chunk_count,
    )


def reindex_all_documents() -> ReindexSummary:
    documents = metadata_db.list_documents()
    messages: list[str] = []
    succeeded = 0
    failed = 0

    for document in documents:
        try:
            result = reindex_document(document["doc_id"])
            succeeded += 1
            messages.append(f"{result.file_name}: 成功，{result.chunk_count} 个片段")
        except Exception as exc:
            failed += 1
            messages.append(f"{document['original_name']}: 失败，{exc}")

    return ReindexSummary(
        total=len(documents),
        succeeded=succeeded,
        failed=failed,
        messages=messages,
    )


def retrieve_context(
    question: str,
    *,
    top_k: int,
    max_distance: float | None = None,
    selected_doc_ids: list[str] | None = None,
) -> list[dict]:
    if not question.strip():
        raise ValueError("请输入检索问题。")
    settings = get_settings()
    threshold = settings.max_distance if max_distance is None else max_distance
    query_embedding = embed_texts([question.strip()])[0]
    results = query_vectors(
        query_embedding=query_embedding,
        top_k=top_k,
        selected_doc_ids=selected_doc_ids,
    )
    results = [result for result in results if result["distance"] <= threshold]
    for result in results:
        result["source"] = _source_label(result["metadata"])
        result["relevance"] = max(0.0, 1.0 - min(result["distance"], 1.0))
    return results


def answer_question(
    question: str,
    *,
    top_k: int,
    max_distance: float | None = None,
    selected_doc_ids: list[str] | None = None,
) -> tuple[str, list[dict]]:
    contexts = retrieve_context(
        question,
        top_k=top_k,
        max_distance=max_distance,
        selected_doc_ids=selected_doc_ids,
    )
    if not contexts:
        return "没有检索到足够相关的资料。请换一个问题、扩大检索范围，或调高距离阈值。", []

    context_blocks = [
        {"source": context["source"], "text": context["text"]}
        for context in contexts
    ]
    answer = generate_answer(question, context_blocks)
    return answer, contexts
