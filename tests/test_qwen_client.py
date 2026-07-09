from __future__ import annotations

import pytest

from src.qwen_client import _extract_json_object


def test_extract_json_object_accepts_small_wrapper():
    assert _extract_json_object('说明文字 {"ok": true} 结束') == {"ok": True}


def test_extract_json_object_rejects_invalid_output():
    with pytest.raises(ValueError, match="没有返回合法 JSON"):
        _extract_json_object("这不是 JSON")
