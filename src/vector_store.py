from __future__ import annotations

from pathlib import Path
from typing import Any

import chromadb
from chromadb.config import Settings as ChromaSettings

from .chunking import TextChunk
from .config import CHROMA_DIR, ensure_data_dirs


COLLECTION_NAME = "local_rag_documents"


def get_collection():
    ensure_data_dirs()
    client = chromadb.PersistentClient(
        path=str(CHROMA_DIR),
        settings=ChromaSettings(anonymized_telemetry=False),
    )
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
        embedding_function=None,
    )


def vector_count() -> int:
    return get_collection().count()


def delete_document_vectors(doc_id: str) -> None:
    collection = get_collection()
    collection.delete(where={"doc_id": doc_id})


def upsert_document_chunks(
    *,
    doc_id: str,
    file_name: str,
    file_type: str,
    file_path: Path,
    chunks: list[TextChunk],
    embeddings: list[list[float]],
) -> None:
    if len(chunks) != len(embeddings):
        raise ValueError("chunks 和 embeddings 数量不一致。")

    collection = get_collection()
    ids = [f"{doc_id}:{chunk.chunk_index}" for chunk in chunks]
    metadatas = [
        {
            "doc_id": doc_id,
            "file_name": file_name,
            "file_type": file_type,
            "file_path": str(file_path),
            "page": chunk.page,
            "chunk_index": chunk.chunk_index,
            "heading": chunk.heading,
        }
        for chunk in chunks
    ]
    documents = [chunk.text for chunk in chunks]

    collection.upsert(
        ids=ids,
        embeddings=embeddings,
        documents=documents,
        metadatas=metadatas,
    )


def query_vectors(
    *,
    query_embedding: list[float],
    top_k: int,
    selected_doc_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    collection = get_collection()
    if collection.count() == 0:
        return []

    where = None
    if selected_doc_ids:
        where = (
            {"doc_id": selected_doc_ids[0]}
            if len(selected_doc_ids) == 1
            else {"doc_id": {"$in": selected_doc_ids}}
        )

    raw = collection.query(
        query_embeddings=[query_embedding],
        n_results=top_k,
        where=where,
        include=["documents", "metadatas", "distances"],
    )

    results: list[dict[str, Any]] = []
    ids = raw.get("ids", [[]])[0]
    documents = raw.get("documents", [[]])[0]
    metadatas = raw.get("metadatas", [[]])[0]
    distances = raw.get("distances", [[]])[0]

    for chunk_id, text, metadata, distance in zip(ids, documents, metadatas, distances):
        results.append(
            {
                "id": chunk_id,
                "text": text,
                "metadata": metadata or {},
                "distance": float(distance),
            }
        )
    return results
