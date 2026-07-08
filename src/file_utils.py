from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .config import UPLOAD_DIR, ensure_data_dirs


ALLOWED_EXTENSIONS = {".md", ".txt", ".pdf", ".docx"}


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def get_extension(file_name: str) -> str:
    return Path(file_name).suffix.lower()


def validate_file_name(file_name: str) -> str:
    extension = get_extension(file_name)
    if extension not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise ValueError(f"暂不支持 {extension or '无扩展名'} 文件。当前支持：{allowed}")
    return extension


def safe_file_name(file_name: str) -> str:
    path = Path(file_name)
    stem = re.sub(r"[^a-zA-Z0-9._\-\u4e00-\u9fff]+", "_", path.stem).strip("._")
    if not stem:
        stem = "document"
    return f"{stem}{path.suffix.lower()}"


def save_uploaded_payload(original_name: str, payload: bytes, file_hash: str) -> Path:
    ensure_data_dirs()
    extension = validate_file_name(original_name)
    stored_name = f"{file_hash[:12]}_{safe_file_name(original_name)}"
    if not stored_name.endswith(extension):
        stored_name = f"{stored_name}{extension}"
    target_path = UPLOAD_DIR / stored_name
    target_path.write_bytes(payload)
    return target_path
