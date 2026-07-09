from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.writing_agents.real_cases import REAL_CASES  # noqa: E402


OUTPUT_ROOT = PROJECT_ROOT / "sample_docs" / "real_cases"
USER_AGENT = "local-rag-qwen-evaluation-builder/1.0"


def _curated_hash(source: dict) -> str:
    payload = {
        key: source.get(key)
        for key in (
            "source_id",
            "title",
            "publisher",
            "url",
            "published",
            "excerpt",
            "summary_zh",
            "facts",
            "notes",
            "usage_note",
        )
    }
    return hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()


def _normalized_hash(payload: bytes, content_type: str) -> str:
    if "html" not in content_type.lower():
        return hashlib.sha256(payload).hexdigest()
    text = payload.decode("utf-8", errors="replace")
    text = re.sub(r"<script\b[^>]*>.*?</script>", "", text, flags=re.I | re.S)
    text = re.sub(r"<style\b[^>]*>.*?</style>", "", text, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fetch(url: str) -> tuple[str, str]:
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response = requests.get(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept-Language": "en-US,en;q=0.8,zh-CN;q=0.5",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                },
                timeout=(15, 60),
            )
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            return _normalized_hash(response.content, content_type), content_type
        except requests.RequestException as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(1 + attempt)
    raise RuntimeError(f"抓取失败：{url}：{last_error}") from last_error


def _source_markdown(source: dict, accessed_at: str, content_hash: str) -> str:
    facts = "\n".join(f"- {item}" for item in source["facts"])
    return "\n".join(
        [
            f"# {source['title']}",
            "",
            "## 来源元数据",
            "",
            f"- source_id: `{source['source_id']}`",
            f"- 发布机构：{source['publisher']}",
            f"- 原始 URL：{source['url']}",
            f"- 发布时间：{source.get('published') or '页面未明确'}",
            f"- 访问时间：{accessed_at}",
            f"- 规范化内容 SHA-256：`{content_hash}`",
            f"- 整理内容 SHA-256：`{source.get('curated_sha256', '')}`",
            f"- 抓取状态：{source.get('fetch_status', 'fetched')}",
            f"- 哈希依据：{source.get('hash_basis', 'remote_content')}",
            (
                f"- 抓取备注：{source['fetch_error']}"
                if source.get("fetch_error")
                else "- 抓取备注：无"
            ),
            "",
            "## 原文短摘录",
            "",
            f"> {source['excerpt']}",
            "",
            "## 中文摘要",
            "",
            source["summary_zh"],
            "",
            "## 可验证事实",
            "",
            facts,
            "",
            "## 观点、推断与争议边界",
            "",
            source["notes"],
            "",
            "## 版权与使用说明",
            "",
            source["usage_note"],
            "",
            "本文件只保存研究所需的短摘录、人工摘要和来源元数据，不保存网页全文或图片。",
            "",
        ]
    )


def _archive_changed_snapshot(case_dir: Path, stamp: str) -> None:
    existing = list(case_dir.glob("source_*.md"))
    manifest = case_dir / "source_manifest.json"
    if not existing and not manifest.exists():
        return
    history = case_dir / "history" / stamp
    history.mkdir(parents=True, exist_ok=True)
    for path in [*existing, manifest]:
        if path.exists():
            shutil.copy2(path, history / path.name)


def build_case(case: dict, *, force: bool = False) -> dict:
    case_dir = OUTPUT_ROOT / case["case_id"]
    case_dir.mkdir(parents=True, exist_ok=True)
    accessed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    stamp = accessed_at.replace(":", "").replace("+", "_")
    old_manifest_path = case_dir / "source_manifest.json"
    old_manifest = {}
    if old_manifest_path.exists():
        old_manifest = json.loads(old_manifest_path.read_text(encoding="utf-8"))
    old_hashes = {
        item["source_id"]: item.get("content_sha256")
        for item in old_manifest.get("sources", [])
    }
    old_curated_hashes = {
        item["source_id"]: item.get("curated_sha256")
        for item in old_manifest.get("sources", [])
    }

    fetched = []
    fetch_warnings = []
    changed = force
    for source in case["sources"]:
        curated_hash = _curated_hash(source)
        try:
            content_hash, content_type = _fetch(source["url"])
            fetch_status = "fetched"
            hash_basis = "remote_content"
            fetch_error = ""
        except RuntimeError as exc:
            fallback_payload = json.dumps(
                {
                    "url": source["url"],
                    "excerpt": source["excerpt"],
                    "summary_zh": source["summary_zh"],
                    "facts": source["facts"],
                    "notes": source["notes"],
                },
                ensure_ascii=False,
                sort_keys=True,
            ).encode("utf-8")
            content_hash = hashlib.sha256(fallback_payload).hexdigest()
            content_type = "curated/metadata"
            fetch_status = "curated_fallback"
            hash_basis = "curated_metadata"
            fetch_error = str(exc)
            fetch_warnings.append(
                {
                    "source_id": source["source_id"],
                    "error": fetch_error,
                }
            )
        fetched.append(
            {
                **source,
                "content_sha256": content_hash,
                "content_type": content_type,
                "accessed_at": accessed_at,
                "fetch_status": fetch_status,
                "hash_basis": hash_basis,
                "fetch_error": fetch_error,
                "curated_sha256": curated_hash,
            }
        )
        if (
            old_hashes.get(source["source_id"]) != content_hash
            or old_curated_hashes.get(source["source_id"]) != curated_hash
        ):
            changed = True

    if changed:
        _archive_changed_snapshot(case_dir, stamp)
        for index, source in enumerate(fetched, start=1):
            path = case_dir / f"source_{index:02d}.md"
            path.write_text(
                _source_markdown(
                    source,
                    accessed_at,
                    source["content_sha256"],
                ),
                encoding="utf-8",
            )

    case_payload = {
        key: value
        for key, value in case.items()
        if key not in {"sources", "expected"}
    }
    case_payload["source_ids"] = [
        source["source_id"] for source in case["sources"]
    ]
    (case_dir / "case.json").write_text(
        json.dumps(case_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (case_dir / "expected_claims.json").write_text(
        json.dumps(case["expected"], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    manifest = {
        "case_id": case["case_id"],
        "snapshot_created_at": accessed_at,
        "changed": changed,
        "sources": [
            {
                "source_id": item["source_id"],
                "title": item["title"],
                "publisher": item["publisher"],
                "url": item["url"],
                "published": item.get("published", ""),
                "accessed_at": item["accessed_at"],
                "content_type": item["content_type"],
                "content_sha256": item["content_sha256"],
                "curated_sha256": item["curated_sha256"],
                "fetch_status": item["fetch_status"],
                "hash_basis": item["hash_basis"],
                "fetch_error": item["fetch_error"],
                "usage_note": item["usage_note"],
            }
            for item in fetched
        ],
    }
    if changed or not old_manifest_path.exists():
        old_manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return {
        "case_id": case["case_id"],
        "changed": changed,
        "source_count": len(fetched),
        "fetch_warnings": fetch_warnings,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", action="append", dest="case_ids")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    selected = [
        case
        for case in REAL_CASES
        if not args.case_ids or case["case_id"] in args.case_ids
    ]
    if args.case_ids and len(selected) != len(set(args.case_ids)):
        known = ", ".join(case["case_id"] for case in REAL_CASES)
        raise SystemExit(f"存在未知案例。可用案例：{known}")
    results = [build_case(case, force=args.force) for case in selected]
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
