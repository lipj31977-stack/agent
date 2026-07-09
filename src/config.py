from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
CHROMA_DIR = DATA_DIR / "chroma"
METADATA_DB_PATH = DATA_DIR / "metadata.sqlite"
LANGGRAPH_DB_PATH = DATA_DIR / "langgraph_checkpoints.sqlite"

DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_CHAT_MODEL = "qwen3.7-max"
DEFAULT_EMBEDDING_MODEL = "text-embedding-v4"

load_dotenv(PROJECT_ROOT / ".env")


def _int_env(name: str, default: int) -> int:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        return int(raw_value)
    except ValueError:
        return default


def _float_env(name: str, default: float) -> float:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        return float(raw_value)
    except ValueError:
        return default


def _bool_env(name: str, default: bool = False) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    qwen_api_key: str
    qwen_base_url: str
    qwen_model: str
    qwen_embedding_model: str
    qwen_enable_thinking: bool
    chunk_size: int
    chunk_overlap: int
    top_k: int
    max_distance: float

    @property
    def has_api_key(self) -> bool:
        return bool(self.qwen_api_key and self.qwen_api_key != "your_api_key_here")

    @property
    def model_label(self) -> str:
        return f"{self.qwen_model} / {self.qwen_embedding_model}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    api_key = os.getenv("QWEN_API_KEY") or os.getenv("DASHSCOPE_API_KEY") or ""
    return Settings(
        qwen_api_key=api_key,
        qwen_base_url=os.getenv("QWEN_BASE_URL", DEFAULT_BASE_URL),
        qwen_model=os.getenv("QWEN_MODEL", DEFAULT_CHAT_MODEL),
        qwen_embedding_model=os.getenv("QWEN_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL),
        qwen_enable_thinking=_bool_env("QWEN_ENABLE_THINKING", default=False),
        chunk_size=_int_env("RAG_CHUNK_SIZE", 900),
        chunk_overlap=_int_env("RAG_CHUNK_OVERLAP", 150),
        top_k=_int_env("RAG_TOP_K", 5),
        max_distance=_float_env("RAG_MAX_DISTANCE", 0.75),
    )


def require_api_key() -> Settings:
    settings = get_settings()
    if not settings.has_api_key:
        raise RuntimeError(
            "未检测到有效的 QWEN_API_KEY。请复制 .env.example 为 .env，并填入阿里云百炼 API Key。"
        )
    return settings


def ensure_data_dirs() -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
