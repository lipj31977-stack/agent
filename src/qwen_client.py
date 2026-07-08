from __future__ import annotations

import json
from typing import Any

from openai import OpenAI

from .config import Settings, require_api_key


def get_client(settings: Settings | None = None) -> OpenAI:
    settings = settings or require_api_key()
    return OpenAI(api_key=settings.qwen_api_key, base_url=settings.qwen_base_url)


def embed_texts(texts: list[str], *, batch_size: int = 10) -> list[list[float]]:
    settings = require_api_key()
    client = get_client(settings)
    embeddings: list[list[float]] = []

    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        response = client.embeddings.create(
            model=settings.qwen_embedding_model,
            input=batch,
        )
        ordered = sorted(response.data, key=lambda item: item.index)
        embeddings.extend([item.embedding for item in ordered])

    return embeddings


def generate_answer(question: str, context_blocks: list[dict[str, str]]) -> str:
    settings = require_api_key()
    client = get_client(settings)
    context_text = "\n\n".join(
        f"[{index}] 来源：{block['source']}\n{block['text']}"
        for index, block in enumerate(context_blocks, start=1)
    )

    messages = [
        {
            "role": "system",
            "content": (
                "你是一个严谨的本地知识库问答助手。只能依据用户提供的资料片段回答。"
                "如果资料不足，必须明确说明缺少哪些信息。回答用简体中文，结构清晰。"
                "引用具体资料时使用 [1]、[2] 这样的编号。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"问题：{question}\n\n"
                f"可用资料片段：\n{context_text}\n\n"
                "请给出答案，并在关键结论后标注引用编号。"
            ),
        },
    ]

    extra_body = {"enable_thinking": settings.qwen_enable_thinking}
    response = client.chat.completions.create(
        model=settings.qwen_model,
        messages=messages,
        temperature=0.2,
        extra_body=extra_body,
    )
    content = response.choices[0].message.content
    return content or ""


def _extract_json_object(text: str) -> dict[str, Any]:
    """从模型输出中解析 JSON 对象。

    Qwen 的 JSON 模式通常会返回纯 JSON；这里保留一次花括号提取，
    方便兼容模型偶尔输出的少量前后缀。
    """

    text = text.strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(f"模型没有返回合法 JSON：{text[:500]}") from None
        payload = json.loads(text[start : end + 1])

    if not isinstance(payload, dict):
        raise ValueError("模型返回的 JSON 不是对象。")
    return payload


def generate_json(
    *,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
) -> dict[str, Any]:
    """调用 Qwen 生成结构化 JSON 对象。

    DashScope 的 OpenAI-compatible JSON 模式要求 messages 中明确出现
    “json” 这个词，所以这里在 user message 末尾重复约束一次。
    """

    settings = require_api_key()
    client = get_client(settings)
    messages = [
        {
            "role": "system",
            "content": (
                f"{system_prompt}\n\n"
                "你必须只输出合法 JSON 对象，不要输出 Markdown、代码块或解释文字。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"{user_prompt}\n\n"
                "最终回答必须是一个合法 json object。"
            ),
        },
    ]
    extra_body = {"enable_thinking": settings.qwen_enable_thinking}
    response = client.chat.completions.create(
        model=settings.qwen_model,
        messages=messages,
        temperature=temperature,
        response_format={"type": "json_object"},
        extra_body=extra_body,
    )
    content = response.choices[0].message.content or ""
    return _extract_json_object(content)
