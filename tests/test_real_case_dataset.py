from __future__ import annotations

import json

from scripts import build_real_case_dataset as builder


class _Response:
    def __init__(self, content: bytes):
        self.content = content
        self.headers = {"content-type": "text/html; charset=utf-8"}

    def raise_for_status(self) -> None:
        return None


def _case() -> dict:
    return {
        "case_id": "test_case",
        "title": "测试案例",
        "topic": "测试主题",
        "characters": ["甲"],
        "sources": [
            {
                "source_id": "X1",
                "title": "来源",
                "publisher": "机构",
                "url": "https://example.test/source",
                "published": "2026-01-01",
                "excerpt": "Short excerpt.",
                "summary_zh": "中文摘要。",
                "facts": ["事实一。"],
                "notes": "无争议。",
                "usage_note": "仅研究使用。",
            }
        ],
        "expected": {"required_claims": []},
    }


def test_builder_saves_curated_snapshot_and_skips_unchanged(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(builder, "OUTPUT_ROOT", tmp_path)
    secret = "DO_NOT_SAVE_COPYRIGHTED_FULL_BODY"
    monkeypatch.setattr(
        builder.requests,
        "get",
        lambda *args, **kwargs: _Response(
            f"<html><body>{secret}</body></html>".encode()
        ),
    )

    first = builder.build_case(_case())
    second = builder.build_case(_case())

    assert first["changed"] is True
    assert second["changed"] is False
    markdown = (tmp_path / "test_case" / "source_01.md").read_text(
        encoding="utf-8"
    )
    assert "中文摘要" in markdown
    assert secret not in markdown
    manifest = json.loads(
        (tmp_path / "test_case" / "source_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["sources"][0]["hash_basis"] == "remote_content"


def test_builder_archives_changed_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "OUTPUT_ROOT", tmp_path)
    payloads = iter([b"<p>v1</p>", b"<p>v2</p>"])
    monkeypatch.setattr(
        builder.requests,
        "get",
        lambda *args, **kwargs: _Response(next(payloads)),
    )

    builder.build_case(_case())
    result = builder.build_case(_case())

    assert result["changed"] is True
    history = tmp_path / "test_case" / "history"
    assert list(history.glob("*/source_01.md"))
    assert list(history.glob("*/source_manifest.json"))


def test_builder_marks_fetch_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "OUTPUT_ROOT", tmp_path)
    monkeypatch.setattr(
        builder,
        "_fetch",
        lambda url: (_ for _ in ()).throw(RuntimeError("offline")),
    )

    result = builder.build_case(_case())

    assert len(result["fetch_warnings"]) == 1
    manifest = json.loads(
        (tmp_path / "test_case" / "source_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    source = manifest["sources"][0]
    assert source["fetch_status"] == "curated_fallback"
    assert source["hash_basis"] == "curated_metadata"
