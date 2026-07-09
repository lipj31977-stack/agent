from __future__ import annotations

import asyncio
import json
import re
import time
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from difflib import unified_diff
from typing import Any, Callable

from src import metadata_db
from src.config import get_settings, require_api_key
from src.qwen_client import generate_json
from src.rag_service import retrieve_context

from . import project_db
from .definitions import get_agent_definition
from .advanced.parallel import run_parallel_sync
from .advanced.router import AgentRouter
from .schemas import (
    ArticleRequest,
    ApprovalDecision,
    CharacterProfile,
    DraftArticle,
    OutlineSection,
    MergePolicy,
    ParallelTask,
    ResearchBrief,
    ReviewIssue,
    ReviewReport,
    SourceSnippet,
    UserEvidence,
    WorkflowState,
    WritingPlan,
)


ProgressCallback = Callable[[str, str, str], None]
_CITATION_PATTERN = re.compile(r"\[((?:S|U)\d+)\]", re.IGNORECASE)
_REVIEW_CATEGORIES = {"research", "character", "writing", "citation"}
_ROUTE_BY_CATEGORY = {
    "research": "researcher",
    "character": "character_curator",
    "writing": "writer",
    "citation": "writer",
}
MAX_REWORK_ROUNDS = 2


@dataclass
class _StepTelemetry:
    model_calls: int = 0


_CURRENT_TELEMETRY: ContextVar[_StepTelemetry | None] = ContextVar(
    "writing_step_telemetry",
    default=None,
)


def _generate_json(**kwargs: Any) -> dict[str, Any]:
    telemetry = _CURRENT_TELEMETRY.get()
    if telemetry is not None:
        telemetry.model_calls += 1
    return generate_json(**kwargs)


@dataclass(frozen=True)
class AgentRunRecord:
    step_id: str
    agent_id: str
    agent_name: str
    status: str
    inputs: list[str]
    outputs: list[str]
    tools: list[str]
    failure_modes: list[str]
    result_markdown: str
    error_message: str = ""
    attempt_count: int = 0
    model_calls: int = 0
    duration_ms: int = 0
    diff_text: str = ""
    route_reason: str = ""


@dataclass(frozen=True)
class WritingWorkflowResult:
    project_id: str
    status: str
    request: ArticleRequest
    plan: WritingPlan
    research_briefs: list[ResearchBrief]
    character_profiles: list[CharacterProfile]
    source_catalog: list[SourceSnippet]
    draft: DraftArticle
    review: ReviewReport
    final_draft: DraftArticle
    final_markdown: str
    warnings: list[str]
    records: list[AgentRunRecord]


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _as_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        value = value.strip()
        return value if value else default
    return str(value).strip() or default


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        return [line.strip("- 　\t") for line in value.splitlines() if line.strip()]
    return [value]


def _as_text_list(value: Any) -> list[str]:
    return [_as_text(item) for item in _as_list(value) if _as_text(item)]


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clip_text(text: str, limit: int = 900) -> str:
    text = text.strip()
    return text if len(text) <= limit else f"{text[:limit]}..."


def _deduplicate(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        key = normalized.casefold()
        if normalized and key not in seen:
            seen.add(key)
            result.append(normalized)
    return result


def _source_from_dict(data: dict[str, Any]) -> SourceSnippet:
    return SourceSnippet(
        source_id=_as_text(data.get("source_id")),
        chunk_id=_as_text(data.get("chunk_id")),
        doc_id=_as_text(data.get("doc_id")),
        file_name=_as_text(data.get("file_name"), "未知来源"),
        text=_as_text(data.get("text")),
        page=_as_int(data.get("page"), 0),
        heading=_as_text(data.get("heading")),
        relevance=float(data.get("relevance", 0.0) or 0.0),
    )


class _SourceRegistry:
    def __init__(self, initial: list[SourceSnippet] | None = None) -> None:
        self._sources: list[SourceSnippet] = []
        self._by_chunk_id: dict[str, SourceSnippet] = {}
        for source in initial or []:
            self._sources.append(source)
            self._by_chunk_id[source.chunk_id] = source

    def add_context(self, context: dict[str, Any]) -> SourceSnippet:
        metadata = context.get("metadata", {})
        chunk_id = _as_text(
            context.get("id"),
            f"{metadata.get('doc_id', '')}:{metadata.get('chunk_index', '')}",
        )
        existing = self._by_chunk_id.get(chunk_id)
        if existing is not None:
            return existing
        source = SourceSnippet(
            source_id=f"S{len(self._sources) + 1}",
            chunk_id=chunk_id,
            doc_id=_as_text(metadata.get("doc_id")),
            file_name=_as_text(
                metadata.get("file_name"),
                context.get("source", "未知来源"),
            ),
            text=_clip_text(_as_text(context.get("text")), 900),
            page=_as_int(metadata.get("page"), 0),
            heading=_as_text(metadata.get("heading")),
            relevance=float(context.get("relevance", 0.0) or 0.0),
        )
        self._sources.append(source)
        self._by_chunk_id[chunk_id] = source
        return source

    def all(self) -> list[SourceSnippet]:
        return list(self._sources)


def _normalize_outline(raw_outline: Any) -> list[OutlineSection]:
    outline: list[OutlineSection] = []
    for item in _as_list(raw_outline):
        if isinstance(item, dict):
            title = _as_text(item.get("title") or item.get("标题"), "未命名章节")
            purpose = _as_text(
                item.get("purpose") or item.get("作用"),
                "说明本章节要解决的问题。",
            )
            key_points = _as_text_list(item.get("key_points") or item.get("要点"))
        else:
            title = _as_text(item, "未命名章节")
            purpose = "围绕人物与文章主题展开。"
            key_points = []
        outline.append(
            OutlineSection(title=title, purpose=purpose, key_points=key_points)
        )
    return outline


def _normalize_writing_plan(
    payload: dict[str, Any],
    request: ArticleRequest,
) -> WritingPlan:
    outline = _normalize_outline(payload.get("outline") or payload.get("sections"))
    if not outline:
        outline = [
            OutlineSection("人物与时代背景", "交代有资料依据的背景。"),
            OutlineSection("关键经历与选择", "按资料梳理关键事件及其影响。"),
            OutlineSection("冲突、影响与评价", "基于来源总结人物的影响和资料边界。"),
        ]

    research_queries = _as_text_list(
        payload.get("research_queries")
        or payload.get("queries")
        or payload.get("调研问题")
    )
    while len(research_queries) < 3:
        fallback_index = len(research_queries) + 1
        research_queries.append(f"{request.topic} 人物资料问题 {fallback_index}")

    inferred_characters = _as_text_list(
        payload.get("character_targets")
        or payload.get("characters")
        or payload.get("主要人物")
    )
    character_targets = _deduplicate(
        [*request.major_characters, *inferred_characters]
    )

    plan = WritingPlan(
        angle=_as_text(
            payload.get("angle") or payload.get("文章角度"),
            f"面向{request.audience}讲述{request.topic}",
        ),
        thesis=_as_text(
            payload.get("thesis") or payload.get("核心论点"),
            f"基于本地资料梳理{request.topic}中的人物经历与影响。",
        ),
        outline=outline,
        research_queries=_deduplicate(research_queries)[:8],
        character_targets=character_targets,
        illustration_slots=[],
        review_criteria=_as_text_list(
            payload.get("review_criteria") or payload.get("审核标准")
        )
        or [
            "具体事实必须有本地资料依据",
            "人物时间线和身份保持一致",
            "正文引用必须可追踪",
            "语言和篇幅符合用户要求",
        ],
    )
    if not plan.character_targets:
        raise ValueError(
            "总编辑未能从主题和资料中确定主要人物。请在“主要人物”中明确填写至少一个名字。"
        )
    return plan


def _plan_from_dict(data: dict[str, Any]) -> WritingPlan:
    return WritingPlan(
        angle=_as_text(data.get("angle")),
        thesis=_as_text(data.get("thesis")),
        outline=[
            OutlineSection(
                title=_as_text(item.get("title")),
                purpose=_as_text(item.get("purpose")),
                key_points=_as_text_list(item.get("key_points")),
            )
            for item in _as_list(data.get("outline"))
            if isinstance(item, dict)
        ],
        research_queries=_as_text_list(data.get("research_queries")),
        character_targets=_as_text_list(data.get("character_targets")),
        illustration_slots=[],
        review_criteria=_as_text_list(data.get("review_criteria")),
    )


def _normalize_research_brief(
    query: str,
    payload: dict[str, Any],
    sources: list[SourceSnippet],
) -> ResearchBrief:
    key_points = _as_text_list(payload.get("key_points") or payload.get("关键观点"))
    if not key_points and sources:
        key_points = [
            f"[{source.source_id}] {_clip_text(source.text, 140)}"
            for source in sources[:3]
        ]
    open_questions = _as_text_list(
        payload.get("open_questions") or payload.get("资料缺口")
    )
    if not sources:
        open_questions.append("本地资料库没有检索到足够相关的片段。")
    return ResearchBrief(
        query=query,
        key_points=key_points,
        sources=sources,
        open_questions=_deduplicate(open_questions),
    )


def _research_brief_from_dict(data: dict[str, Any]) -> ResearchBrief:
    return ResearchBrief(
        query=_as_text(data.get("query")),
        key_points=_as_text_list(data.get("key_points")),
        sources=[
            _source_from_dict(item)
            for item in _as_list(data.get("sources"))
            if isinstance(item, dict)
        ],
        open_questions=_as_text_list(data.get("open_questions")),
    )


def _normalize_character_profile(
    character_name: str,
    payload: dict[str, Any],
    sources: list[SourceSnippet],
) -> CharacterProfile:
    gaps = _as_text_list(
        payload.get("evidence_gaps")
        or payload.get("open_questions")
        or payload.get("资料缺口")
    )
    if not sources:
        gaps.append("没有检索到该人物的可靠本地资料。")
    return CharacterProfile(
        name=character_name,
        background=_as_text(
            payload.get("background") or payload.get("背景"),
            "本地资料不足，无法形成可靠背景描述。",
        ),
        timeline=_as_text_list(payload.get("timeline") or payload.get("时间线")),
        motivations=_as_text_list(payload.get("motivations") or payload.get("动机")),
        conflicts=_as_text_list(payload.get("conflicts") or payload.get("冲突")),
        source_notes=sources,
        evidence_gaps=_deduplicate(gaps),
    )


def _character_profile_from_dict(data: dict[str, Any]) -> CharacterProfile:
    return CharacterProfile(
        name=_as_text(data.get("name")),
        background=_as_text(data.get("background")),
        timeline=_as_text_list(data.get("timeline")),
        motivations=_as_text_list(data.get("motivations")),
        conflicts=_as_text_list(data.get("conflicts")),
        source_notes=[
            _source_from_dict(item)
            for item in _as_list(data.get("source_notes"))
            if isinstance(item, dict)
        ],
        evidence_gaps=_as_text_list(data.get("evidence_gaps")),
    )


def _valid_evidence_ids(
    source_catalog: list[SourceSnippet],
    user_evidence: list[UserEvidence] | None = None,
) -> set[str]:
    return {
        source.source_id.upper() for source in source_catalog
    } | {
        evidence.evidence_id.upper() for evidence in (user_evidence or [])
    }


def _normalize_citation_id(value: str) -> str:
    value = value.strip().upper()
    match = re.fullmatch(r"\[?((?:S|U)\d+)\]?", value)
    return match.group(1) if match else ""


def _normalize_draft(
    payload: dict[str, Any],
    plan: WritingPlan,
    source_catalog: list[SourceSnippet],
    user_evidence: list[UserEvidence] | None = None,
) -> DraftArticle:
    body = _as_text(
        payload.get("body_markdown") or payload.get("body") or payload.get("正文")
    )
    if not body:
        sections = "\n\n".join(
            f"## {section.title}\n\n{section.purpose}" for section in plan.outline
        )
        body = f"# {_as_text(payload.get('title'), '人物文章初稿')}\n\n{sections}"
    valid_ids = _valid_evidence_ids(source_catalog, user_evidence)
    explicit_ids = {
        citation_id
        for citation_id in (
            _normalize_citation_id(item)
            for item in _as_text_list(
                payload.get("citations") or payload.get("引用")
            )
        )
        if citation_id in valid_ids
    }
    inline_ids = {
        match.group(1).upper() for match in _CITATION_PATTERN.finditer(body)
    }
    citations = sorted(
        explicit_ids | (inline_ids & valid_ids),
        key=lambda item: int(item[1:]),
    )
    return DraftArticle(
        title=_as_text(
            payload.get("title") or payload.get("标题"),
            plan.outline[0].title if plan.outline else "人物文章",
        ),
        summary=_as_text(payload.get("summary") or payload.get("摘要"), plan.thesis),
        body_markdown=body,
        citations=citations,
    )


def _draft_from_dict(data: dict[str, Any]) -> DraftArticle:
    return DraftArticle(
        title=_as_text(data.get("title")),
        summary=_as_text(data.get("summary")),
        body_markdown=_as_text(data.get("body_markdown")),
        citations=_as_text_list(data.get("citations")),
    )


def _unknown_citations(
    draft: DraftArticle,
    source_catalog: list[SourceSnippet],
    user_evidence: list[UserEvidence] | None = None,
) -> list[str]:
    valid_ids = _valid_evidence_ids(source_catalog, user_evidence)
    used_ids = {
        match.group(1).upper()
        for match in _CITATION_PATTERN.finditer(draft.body_markdown)
    }
    return sorted(used_ids - valid_ids, key=lambda item: int(item[1:]))


def _normalize_review(
    payload: dict[str, Any],
    draft: DraftArticle,
    source_catalog: list[SourceSnippet],
    user_evidence: list[UserEvidence] | None = None,
) -> ReviewReport:
    issues: list[ReviewIssue] = []
    for item in _as_list(payload.get("issues") or payload.get("问题")):
        if isinstance(item, dict):
            category = _as_text(
                item.get("category") or item.get("类别"),
                "writing",
            ).lower()
            if category not in _REVIEW_CATEGORIES:
                category = "writing"
            route_to = _as_text(
                item.get("route_to"),
                _ROUTE_BY_CATEGORY[category],
            )
            issues.append(
                ReviewIssue(
                    severity=_as_text(
                        item.get("severity") or item.get("严重程度"),
                        "medium",
                    ),
                    category=category,
                    message=_as_text(
                        item.get("message") or item.get("问题描述"),
                        "需要补充说明。",
                    ),
                    suggested_fix=_as_text(
                        item.get("suggested_fix") or item.get("修改建议"),
                        "根据现有资料补充或收紧表述。",
                    ),
                    route_to=route_to,
                )
            )
        elif _as_text(item):
            issues.append(
                ReviewIssue(
                    severity="medium",
                    category="writing",
                    message=_as_text(item),
                    suggested_fix="根据问题调整文章，但不得新增无来源事实。",
                    route_to="writer",
                )
            )

    if not draft.citations:
        issues.append(
            ReviewIssue(
                severity="high",
                category="citation",
                message="草稿没有有效的来源编号。",
                suggested_fix="在有资料依据的结论后加入有效的 [S编号]。",
                route_to="writer",
            )
        )
    unknown = _unknown_citations(draft, source_catalog, user_evidence)
    if unknown:
        issues.append(
            ReviewIssue(
                severity="high",
                category="citation",
                message=f"草稿包含未知来源编号：{', '.join(unknown)}。",
                suggested_fix="删除未知编号或改为来源目录中存在的编号。",
                route_to="writer",
            )
        )

    return ReviewReport(
        overall_score=max(
            0,
            min(100, _as_int(payload.get("overall_score") or payload.get("score"), 70)),
        ),
        issues=issues,
        missing_sources=_as_text_list(
            payload.get("missing_sources") or payload.get("缺失来源")
        ),
        revision_instructions=_as_text_list(
            payload.get("revision_instructions") or payload.get("修订指令")
        )
        or [issue.suggested_fix for issue in issues],
    )


def _review_from_dict(data: dict[str, Any]) -> ReviewReport:
    return ReviewReport(
        overall_score=_as_int(data.get("overall_score"), 0),
        issues=[
            ReviewIssue(
                severity=_as_text(item.get("severity")),
                category=_as_text(item.get("category")),
                message=_as_text(item.get("message")),
                suggested_fix=_as_text(item.get("suggested_fix")),
                route_to=_as_text(
                    item.get("route_to"),
                    _ROUTE_BY_CATEGORY.get(
                        _as_text(item.get("category"), "writing"),
                        "writer",
                    ),
                ),
            )
            for item in _as_list(data.get("issues"))
            if isinstance(item, dict)
        ],
        missing_sources=_as_text_list(data.get("missing_sources")),
        revision_instructions=_as_text_list(data.get("revision_instructions")),
    )


def _request_from_dict(data: dict[str, Any]) -> ArticleRequest:
    return ArticleRequest(
        topic=_as_text(data.get("topic")),
        article_type=_as_text(data.get("article_type"), "人物故事"),
        audience=_as_text(data.get("audience"), "普通读者"),
        style=_as_text(data.get("style"), "清晰、克制、有依据"),
        word_count=_as_int(data.get("word_count"), 2000),
        major_characters=_as_text_list(data.get("major_characters")),
        selected_doc_ids=_as_text_list(data.get("selected_doc_ids")),
        notes=_as_text(data.get("notes")),
    )


def generate_writing_plan(
    request: ArticleRequest,
    human_feedback: str = "",
) -> WritingPlan:
    agent = get_agent_definition("chief_editor")
    payload = _generate_json(
        system_prompt=agent.system_prompt,
        user_prompt=(
            "请根据人物类 ArticleRequest 生成 WritingPlan JSON。\n"
            "JSON 字段必须包含：angle, thesis, outline, research_queries, "
            "character_targets, review_criteria。\n"
            "outline 每项包含 title, purpose, key_points。\n"
            "character_targets 至少包含一个从主题中识别出的主要人物；如果用户已经"
            "指定人物，必须保留。不要规划插图。\n\n"
            f"ArticleRequest:\n{_json(asdict(request))}\n\n"
            f"Human feedback:\n{human_feedback or '无'}"
        ),
    )
    return _normalize_writing_plan(payload, request)


def run_research(
    plan: WritingPlan,
    selected_doc_ids: list[str] | None,
    registry: _SourceRegistry,
    branch_records: list[dict[str, Any]] | None = None,
) -> list[ResearchBrief]:
    agent = get_agent_definition("researcher")
    settings = get_settings()
    briefs: list[ResearchBrief] = []

    def execute_query(query: str) -> dict[str, Any]:
        contexts = retrieve_context(
            query,
            top_k=settings.top_k,
            max_distance=settings.max_distance,
            selected_doc_ids=selected_doc_ids,
        )
        if contexts:
            context_payload = [
                {
                    "file_name": context.get("source", "未知来源"),
                    "text": context.get("text", ""),
                }
                for context in contexts
            ]
            payload = _generate_json(
                system_prompt=agent.system_prompt,
                user_prompt=(
                    "请只基于 contexts 生成 ResearchBrief JSON。\n"
                    "字段必须包含 key_points 和 open_questions。每个关键观点必须带"
                    "对应的 [S编号]，不得使用模型常识补充事实。\n\n"
                    f"query:\n{query}\n\ncontexts:\n{_json(context_payload)}"
                ),
            )
        else:
            payload = {
                "key_points": [],
                "open_questions": ["没有检索到相关本地资料。"],
            }
        return {"query": query, "contexts": contexts, "payload": payload}

    async def worker(task: ParallelTask) -> dict[str, Any]:
        return await asyncio.to_thread(
            execute_query,
            _as_text(task.payload.get("query")),
        )

    tasks = [
        ParallelTask(
            task_id=f"research_{index}",
            agent_id="researcher",
            payload={"query": query},
            order=index,
        )
        for index, query in enumerate(plan.research_queries)
    ]
    results = run_parallel_sync(
        tasks,
        worker,
        max_parallelism=min(4, max(1, len(tasks))),
        merge_policy=MergePolicy(
            allow_partial=True,
            minimum_successes=0,
            deterministic_order=True,
        ),
    )
    if branch_records is not None:
        branch_records.extend(asdict(result) for result in results)
    for result in results:
        if result.status != "completed":
            query = _as_text(
                next(
                    task.payload["query"]
                    for task in tasks
                    if task.task_id == result.task_id
                )
            )
            briefs.append(
                _normalize_research_brief(
                    query,
                    {
                        "key_points": [],
                        "open_questions": [
                            f"并行调研分支失败：{result.error_message}"
                        ],
                    },
                    [],
                )
            )
            continue
        output = result.output
        sources = [
            registry.add_context(context) for context in output["contexts"]
        ]
        briefs.append(
            _normalize_research_brief(
                output["query"],
                output["payload"],
                sources,
            )
        )
    return briefs


def generate_character_profile(
    character_name: str,
    plan: WritingPlan,
    selected_doc_ids: list[str] | None,
    registry: _SourceRegistry,
) -> CharacterProfile:
    agent = get_agent_definition("character_curator")
    settings = get_settings()
    query = (
        f"{character_name} 背景 生平 时间线 关键事件 动机 冲突 "
        f"{plan.angle}"
    )
    contexts = retrieve_context(
        query,
        top_k=max(settings.top_k, 5),
        max_distance=settings.max_distance,
        selected_doc_ids=selected_doc_ids,
    )
    sources = [registry.add_context(context) for context in contexts]
    if not sources:
        return _normalize_character_profile(character_name, {}, [])

    payload = _generate_json(
        system_prompt=agent.system_prompt,
        user_prompt=(
            "请只根据 contexts 为指定人物生成 CharacterProfile JSON。\n"
            "字段必须包含 background, timeline, motivations, conflicts, "
            "evidence_gaps。具体描述使用 [S编号] 标明依据；资料未明确说明的动机"
            "必须留空或列入 evidence_gaps，不得推测。\n\n"
            f"character_name:\n{character_name}\n\n"
            f"WritingPlan:\n{_json(asdict(plan))}\n\n"
            f"contexts:\n{_json([asdict(source) for source in sources])}"
        ),
    )
    return _normalize_character_profile(character_name, payload, sources)


def generate_character_profiles_parallel(
    plan: WritingPlan,
    selected_doc_ids: list[str] | None,
    registry: _SourceRegistry,
) -> tuple[list[CharacterProfile], list[dict[str, Any]]]:
    settings = get_settings()
    agent = get_agent_definition("character_curator")

    def execute_character(name: str) -> dict[str, Any]:
        query = f"{name} 背景 生平 时间线 关键事件 动机 冲突 {plan.angle}"
        contexts = retrieve_context(
            query,
            top_k=max(settings.top_k, 5),
            max_distance=settings.max_distance,
            selected_doc_ids=selected_doc_ids,
        )
        if not contexts:
            return {"name": name, "contexts": [], "payload": {}}
        payload = _generate_json(
            system_prompt=agent.system_prompt,
            user_prompt=(
                "请只根据 contexts 为人物生成 CharacterProfile JSON，字段包含 "
                "background, timeline, motivations, conflicts, evidence_gaps。"
                "不得推测。\n\n"
                f"character_name={name}\ncontexts={_json(contexts)}"
            ),
        )
        return {"name": name, "contexts": contexts, "payload": payload}

    async def worker(task: ParallelTask) -> dict[str, Any]:
        return await asyncio.to_thread(
            execute_character,
            _as_text(task.payload["name"]),
        )

    tasks = [
        ParallelTask(
            task_id=f"character_{index}",
            agent_id="character_curator",
            payload={"name": name},
            order=index,
        )
        for index, name in enumerate(plan.character_targets)
    ]
    results = run_parallel_sync(
        tasks,
        worker,
        max_parallelism=min(4, max(1, len(tasks))),
        merge_policy=MergePolicy(
            allow_partial=True,
            minimum_successes=0,
            deterministic_order=True,
        ),
    )
    profiles = []
    for result in results:
        if result.status != "completed":
            name = _as_text(
                next(
                    task.payload["name"]
                    for task in tasks
                    if task.task_id == result.task_id
                )
            )
            profiles.append(
                _normalize_character_profile(
                    name,
                    {
                        "evidence_gaps": [
                            f"并行人物分支失败：{result.error_message}"
                        ]
                    },
                    [],
                )
            )
            continue
        output = result.output
        sources = [
            registry.add_context(context) for context in output["contexts"]
        ]
        profiles.append(
            _normalize_character_profile(
                output["name"],
                output["payload"],
                sources,
            )
        )
    return profiles, [asdict(result) for result in results]


def generate_draft(
    request: ArticleRequest,
    plan: WritingPlan,
    research_briefs: list[ResearchBrief],
    character_profiles: list[CharacterProfile],
    source_catalog: list[SourceSnippet],
    user_evidence: list[UserEvidence] | None = None,
) -> DraftArticle:
    agent = get_agent_definition("writer")
    payload = _generate_json(
        system_prompt=agent.system_prompt,
        user_prompt=(
            "请生成 DraftArticle JSON，字段必须包含 title, summary, "
            "body_markdown, citations。\n"
            f"正文必须是 Markdown，围绕人物展开；正文长度必须控制在 "
            f"{round(request.word_count * 0.8)}～{round(request.word_count * 1.2)} "
            "字，不要重复标题、摘要或为了凑字数重复资料。所有具体事实只能"
            "来自 ResearchBrief 和 CharacterProfile，并在相关句子后使用来源目录中"
            "存在的 [S编号]，人工补充事实使用 [U编号]。资料不足的部分明确说明，"
            "禁止使用模型常识补全。citations 只列实际使用的 S/U 编号。\n\n"
            f"ArticleRequest:\n{_json(asdict(request))}\n\n"
            f"WritingPlan:\n{_json(asdict(plan))}\n\n"
            f"ResearchBrief[]:\n{_json([asdict(item) for item in research_briefs])}\n\n"
            f"CharacterProfile[]:\n{_json([asdict(item) for item in character_profiles])}\n\n"
            f"SourceCatalog:\n{_json([asdict(item) for item in source_catalog])}\n\n"
            f"UserEvidence:\n{_json([asdict(item) for item in (user_evidence or [])])}"
        ),
    )
    return _normalize_draft(payload, plan, source_catalog, user_evidence)


def review_draft(
    request: ArticleRequest,
    plan: WritingPlan,
    research_briefs: list[ResearchBrief],
    character_profiles: list[CharacterProfile],
    source_catalog: list[SourceSnippet],
    draft: DraftArticle,
    user_evidence: list[UserEvidence] | None = None,
) -> ReviewReport:
    agent = get_agent_definition("reviewer")
    payload = _generate_json(
        system_prompt=agent.system_prompt,
        user_prompt=(
            "请审核人物 DraftArticle，输出 ReviewReport JSON。\n"
            "字段必须包含 overall_score, issues, missing_sources, "
            "revision_instructions；issues 每项包含 severity, category, message, "
            "suggested_fix, route_to。category 只能是 research、character、"
            "writing、citation，route_to 分别指向 researcher、character_curator "
            "或 writer。\n"
            "检查人物身份和时间线一致性、事实是否有来源、引用编号是否合法、文章结构、"
            "目标字数和用户要求。若正文超出目标字数 ±20%，必须生成 high 严重度的 "
            "writing 问题并要求压缩或补足。不要建议加入来源目录之外的新事实。\n\n"
            f"ArticleRequest:\n{_json(asdict(request))}\n\n"
            f"WritingPlan:\n{_json(asdict(plan))}\n\n"
            f"ResearchBrief[]:\n{_json([asdict(item) for item in research_briefs])}\n\n"
            f"CharacterProfile[]:\n{_json([asdict(item) for item in character_profiles])}\n\n"
            f"SourceCatalog:\n{_json([asdict(item) for item in source_catalog])}\n\n"
            f"UserEvidence:\n{_json([asdict(item) for item in (user_evidence or [])])}\n\n"
            f"DraftArticle:\n{_json(asdict(draft))}"
        ),
    )
    report = _normalize_review(payload, draft, source_catalog, user_evidence)
    cjk_count = len(re.findall(r"[\u3400-\u9fff]", draft.body_markdown))
    latin_words = len(
        re.findall(
            r"\b[A-Za-z0-9][A-Za-z0-9'-]*\b",
            draft.body_markdown,
        )
    )
    actual_words = cjk_count + latin_words
    minimum = round(request.word_count * 0.8)
    maximum = round(request.word_count * 1.2)
    if actual_words > maximum:
        direction = "压缩"
        word_issue = ReviewIssue(
            severity="high",
            category="writing",
            message=(
                f"正文约 {actual_words} 字，超出目标区间 "
                f"{minimum}～{maximum} 字。"
            ),
            suggested_fix=(
                f"{direction}正文到 {minimum}～{maximum} 字；"
                "保留核心事实及其引用，删除重复分析。"
            ),
            route_to="writer",
        )
        issues = [
            item
            for item in report.issues
            if "目标字数" not in item.message and "正文约" not in item.message
        ]
        report = ReviewReport(
            overall_score=min(report.overall_score, 70),
            issues=[*issues, word_issue],
            missing_sources=report.missing_sources,
            revision_instructions=[
                *report.revision_instructions,
                word_issue.suggested_fix,
            ],
        )
    return report


def revise_draft(
    request: ArticleRequest,
    draft: DraftArticle,
    review_report: ReviewReport,
    plan: WritingPlan,
    research_briefs: list[ResearchBrief],
    character_profiles: list[CharacterProfile],
    source_catalog: list[SourceSnippet],
    user_evidence: list[UserEvidence] | None = None,
) -> DraftArticle:
    agent = get_agent_definition("writer")
    payload = _generate_json(
        system_prompt=agent.system_prompt,
        user_prompt=(
            "请根据 ReviewReport 修订人物文章，输出新的 DraftArticle JSON。\n"
            "字段必须包含 title, summary, body_markdown, citations。逐条处理审核意见，"
            "只能使用 SourceCatalog 中的 [S编号] 或 UserEvidence 中的 [U编号]；"
            f"正文长度必须控制在 {round(request.word_count * 0.8)}～"
            f"{round(request.word_count * 1.2)} 字。不得新增没有来源的事实，"
            "也不得使用不存在的来源编号。\n\n"
            f"ArticleRequest:\n{_json(asdict(request))}\n\n"
            f"WritingPlan:\n{_json(asdict(plan))}\n\n"
            f"ResearchBrief[]:\n{_json([asdict(item) for item in research_briefs])}\n\n"
            f"CharacterProfile[]:\n{_json([asdict(item) for item in character_profiles])}\n\n"
            f"SourceCatalog:\n{_json([asdict(item) for item in source_catalog])}\n\n"
            f"UserEvidence:\n{_json([asdict(item) for item in (user_evidence or [])])}\n\n"
            f"Original DraftArticle:\n{_json(asdict(draft))}\n\n"
            f"ReviewReport:\n{_json(asdict(review_report))}"
        ),
    )
    return _normalize_draft(payload, plan, source_catalog, user_evidence)


def _execute_step(
    project_id: str,
    *,
    step_id: str,
    step_order: int,
    agent_id: str,
    input_payload: dict[str, Any],
    action: Callable[[], tuple[dict[str, Any], str]],
    progress_callback: ProgressCallback | None,
    route_reason: str = "",
) -> dict[str, Any]:
    existing = project_db.get_step(project_id, step_id)
    if existing and existing["status"] == "completed":
        if progress_callback:
            progress_callback(step_id, "reused", "复用已完成结果")
        return existing["output"]

    agent = get_agent_definition(agent_id)
    project_db.update_project(
        project_id,
        status="running",
        current_step=step_id,
        error_message="",
    )
    previous = project_db.start_step(
        project_id,
        step_id=step_id,
        step_order=step_order,
        agent_id=agent_id,
        input_payload=input_payload,
        route_reason=route_reason,
    )
    if progress_callback:
        progress_callback(step_id, "running", f"{agent.name}正在执行")
    telemetry = _StepTelemetry()
    token = _CURRENT_TELEMETRY.set(telemetry)
    started = time.perf_counter()
    try:
        output_payload, result_markdown = action()
        duration_ms = int((time.perf_counter() - started) * 1000)
        previous_json = (
            _json(previous["output"]).splitlines()
            if previous and previous.get("output")
            else []
        )
        current_json = _json(output_payload).splitlines()
        diff_text = "\n".join(
            unified_diff(
                previous_json,
                current_json,
                fromfile="before",
                tofile="after",
                lineterm="",
            )
        )
        project_db.complete_step(
            project_id,
            step_id=step_id,
            output_payload=output_payload,
            result_markdown=result_markdown,
            model_calls=telemetry.model_calls,
            duration_ms=duration_ms,
            diff_text=diff_text,
        )
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        message = str(exc) or exc.__class__.__name__
        project_db.fail_step(
            project_id,
            step_id=step_id,
            error_message=message,
            model_calls=telemetry.model_calls,
            duration_ms=duration_ms,
        )
        project_db.update_project(
            project_id,
            status="failed",
            current_step=step_id,
            error_message=message,
        )
        if progress_callback:
            progress_callback(step_id, "failed", message)
        raise
    finally:
        _CURRENT_TELEMETRY.reset(token)
    if progress_callback:
        progress_callback(step_id, "completed", f"{agent.name}已完成")
    return output_payload


def _preflight_project(project_id: str, request: ArticleRequest) -> None:
    try:
        require_api_key()
        indexed_ids = {
            item["doc_id"]
            for item in metadata_db.list_documents()
            if item["status"] == "indexed"
        }
        if not indexed_ids:
            raise RuntimeError("没有可用的已入库资料，无法开始人物写作。")
        missing = set(request.selected_doc_ids) - indexed_ids
        if missing:
            raise RuntimeError("所选资料已被删除或尚未成功入库，请重新选择资料。")
    except Exception as exc:
        project_db.update_project(
            project_id,
            status="failed",
            current_step="preflight",
            error_message=str(exc),
        )
        raise


def create_writing_project(
    request: ArticleRequest,
    *,
    approval_mode: bool = True,
    orchestrator: str = "custom",
) -> str:
    if not request.topic.strip():
        raise ValueError("文章主题不能为空。")
    if request.word_count < 500 or request.word_count > 10000:
        raise ValueError("目标字数必须在 500 到 10000 之间。")
    if orchestrator not in {"custom", "langgraph", "single_agent"}:
        raise ValueError("orchestrator 必须是 custom、langgraph 或 single_agent。")
    return project_db.create_project(
        asdict(request),
        approval_mode=approval_mode,
        orchestrator=orchestrator,
    )


def _records_for_project(project_id: str) -> list[AgentRunRecord]:
    records: list[AgentRunRecord] = []
    for step in project_db.list_steps(project_id):
        agent = get_agent_definition(step["agent_id"])
        records.append(
            AgentRunRecord(
                step_id=step["step_id"],
                agent_id=agent.agent_id,
                agent_name=agent.name,
                status=step["status"],
                inputs=list(agent.inputs),
                outputs=list(agent.outputs),
                tools=list(agent.tools),
                failure_modes=list(agent.failure_modes),
                result_markdown=step["result_markdown"],
                error_message=step["error_message"],
                attempt_count=step["attempt_count"],
                model_calls=step.get("model_calls", 0),
                duration_ms=step.get("duration_ms", 0),
                diff_text=step.get("diff_text", ""),
                route_reason=step.get("route_reason", ""),
            )
        )
    return records


def _workflow_state(project_id: str) -> WorkflowState:
    project = project_db.get_project(project_id)
    if project is None:
        raise ValueError("写作项目不存在。")
    return WorkflowState(
        project_id=project_id,
        status=project["status"],
        current_step=project["current_step"],
        approval_checkpoint=project.get("approval_checkpoint", ""),
        rework_count=project.get("rework_count", 0),
        orchestrator=project.get("orchestrator", "custom"),
        warnings=project["warnings"],
        error_message=project["error_message"],
        metrics=project_db.project_metrics(project_id),
    )


def _approval_resolution(
    project_id: str,
    checkpoint: str,
) -> dict[str, Any] | None:
    for approval in reversed(project_db.list_approvals(project_id)):
        if approval["checkpoint"] != checkpoint:
            continue
        if approval["status"] in {"approved", "edited"}:
            return approval
        if approval["status"] == "pending":
            return None
        if approval["status"] == "rejected":
            return None
    return None


def _pause_for_approval(
    project_id: str,
    *,
    checkpoint: str,
    status: str,
    payload: dict[str, Any],
    progress_callback: ProgressCallback | None,
) -> WorkflowState:
    project_db.create_approval(
        project_id,
        checkpoint=checkpoint,
        payload=payload,
    )
    project_db.update_project(
        project_id,
        status=status,
        current_step=f"approval_{checkpoint}",
        approval_checkpoint=checkpoint,
        error_message="",
    )
    if progress_callback:
        progress_callback(
            f"approval_{checkpoint}",
            "waiting",
            "等待人工审批",
        )
    return _workflow_state(project_id)


def _apply_plan_approval(
    plan: WritingPlan,
    approval: dict[str, Any] | None,
) -> WritingPlan:
    if not approval or approval["status"] != "edited":
        return plan
    patches = approval["decision"].get("patches", {})
    patched = patches.get("plan", patches)
    if not isinstance(patched, dict):
        raise ValueError("写作计划审批补丁必须是 JSON 对象。")
    merged = {**asdict(plan), **patched}
    updated = _plan_from_dict(merged)
    if not updated.character_targets:
        raise ValueError("编辑后的写作计划必须至少包含一个主要人物。")
    return updated


def _apply_profile_approval(
    profiles: list[CharacterProfile],
    approval: dict[str, Any] | None,
) -> list[CharacterProfile]:
    if not approval or approval["status"] != "edited":
        return profiles
    patches = approval["decision"].get("patches", {})
    raw_profiles = patches.get("character_profiles", patches)
    if not isinstance(raw_profiles, list):
        raise ValueError("人物档案审批补丁必须是 JSON 数组。")
    updated = [
        _character_profile_from_dict(item)
        for item in raw_profiles
        if isinstance(item, dict)
    ]
    if not updated:
        raise ValueError("编辑后至少需要保留一个人物档案。")
    return updated


def _load_user_evidence(project_id: str) -> list[UserEvidence]:
    return [
        UserEvidence(
            evidence_id=item["evidence_id"],
            text=item["text"],
            checkpoint=item["checkpoint"],
            created_at=item["created_at"],
        )
        for item in project_db.list_user_evidence(project_id)
    ]


def _select_rework_route(review: ReviewReport) -> tuple[str, str, str] | None:
    actionable = [
        issue
        for issue in review.issues
        if issue.severity.lower() == "high"
    ]
    if review.overall_score >= 80 and not actionable:
        return None
    candidates = actionable or review.issues
    priority = {"research": 0, "character": 1, "citation": 2, "writing": 3}
    if not candidates:
        return ("writing", "writer", f"审核得分 {review.overall_score} 低于 80")
    issue = sorted(
        candidates,
        key=lambda item: priority.get(item.category, 3),
    )[0]
    category = (
        issue.category if issue.category in _REVIEW_CATEGORIES else "writing"
    )
    return (
        category,
        _ROUTE_BY_CATEGORY[category],
        issue.message,
    )


def _profiles_rework_output(
    plan: WritingPlan,
    selected_doc_ids: list[str] | None,
    registry: _SourceRegistry,
) -> tuple[dict[str, Any], str]:
    profiles, branch_results = generate_character_profiles_parallel(
        plan,
        selected_doc_ids,
        registry,
    )
    return (
        {
            "character_profiles": [asdict(item) for item in profiles],
            "source_catalog": [asdict(item) for item in registry.all()],
            "branch_results": branch_results,
        },
        "\n\n".join(format_character_profile_markdown(item) for item in profiles),
    )


def run_writing_project(
    project_id: str,
    *,
    progress_callback: ProgressCallback | None = None,
) -> WorkflowState:
    project = project_db.get_project(project_id)
    if project is None:
        raise ValueError("写作项目不存在。")
    if project["status"] in {
        "waiting_plan_approval",
        "waiting_profile_approval",
        "waiting_manual_intervention",
        "completed",
        "completed_with_warnings",
    }:
        return _workflow_state(project_id)
    request = _request_from_dict(project["request"])
    metrics = project_db.project_metrics(project_id)
    if (
        metrics["model_calls"] >= 30
        or metrics["duration_ms"] >= 600_000
    ) and _approval_resolution(project_id, "manual_intervention") is None:
        return _pause_for_approval(
            project_id,
            checkpoint="manual_intervention",
            status="waiting_manual_intervention",
            payload={
                "reason": "执行预算已耗尽",
                "metrics": metrics,
            },
            progress_callback=progress_callback,
        )
    _preflight_project(project_id, request)
    selected_doc_ids = request.selected_doc_ids or None

    rejected_feedback = ""
    for item in reversed(project_db.list_approvals(project_id)):
        if item["checkpoint"] == "plan" and item["status"] == "rejected":
            rejected_feedback = _as_text(item["decision"].get("feedback"))
            break
    plan_output = _execute_step(
        project_id,
        step_id="plan",
        step_order=10,
        agent_id="chief_editor",
        input_payload={"request": asdict(request)},
        action=lambda: _plan_step_output(request, rejected_feedback),
        progress_callback=progress_callback,
    )
    plan = _plan_from_dict(plan_output["plan"])
    plan_approval = _approval_resolution(project_id, "plan")
    if project["approval_mode"] and plan_approval is None:
        return _pause_for_approval(
            project_id,
            checkpoint="plan",
            status="waiting_plan_approval",
            payload={"plan": asdict(plan)},
            progress_callback=progress_callback,
        )
    plan = _apply_plan_approval(plan, plan_approval)
    router_decision = AgentRouter().route(
        has_sources=True,
        character_count=len(plan.character_targets),
        needs_review=True,
    )
    _execute_step(
        project_id,
        step_id="route",
        step_order=15,
        agent_id="chief_editor",
        input_payload={"plan": asdict(plan)},
        action=lambda: (
            {"router_decision": asdict(router_decision)},
            (
                "### RouterDecision\n\n"
                f"- Agent：{'、'.join(router_decision.selected_agents)}\n"
                f"- 原因：{router_decision.reason}"
            ),
        ),
        progress_callback=progress_callback,
    )

    registry = _SourceRegistry()
    research_output = _execute_step(
        project_id,
        step_id="research",
        step_order=20,
        agent_id="researcher",
        input_payload={
            "research_queries": plan.research_queries,
            "selected_doc_ids": request.selected_doc_ids,
        },
        action=lambda: _research_step_output(plan, selected_doc_ids, registry),
        progress_callback=progress_callback,
    )
    research_briefs = [
        _research_brief_from_dict(item)
        for item in _as_list(research_output.get("research_briefs"))
        if isinstance(item, dict)
    ]
    registry = _SourceRegistry(
        [
            _source_from_dict(item)
            for item in _as_list(research_output.get("source_catalog"))
            if isinstance(item, dict)
        ]
    )

    profile_output = _execute_step(
        project_id,
        step_id="characters_parallel",
        step_order=30,
        agent_id="character_curator",
        input_payload={
            "character_names": plan.character_targets,
            "selected_doc_ids": request.selected_doc_ids,
        },
        action=lambda: _profiles_rework_output(
            plan,
            selected_doc_ids,
            registry,
        ),
        progress_callback=progress_callback,
    )
    character_profiles = [
        _character_profile_from_dict(item)
        for item in _as_list(profile_output.get("character_profiles"))
        if isinstance(item, dict)
    ]
    registry = _SourceRegistry(
        [
            _source_from_dict(item)
            for item in _as_list(profile_output.get("source_catalog"))
            if isinstance(item, dict)
        ]
    )

    profile_approval = _approval_resolution(project_id, "profiles")
    if project["approval_mode"] and profile_approval is None:
        return _pause_for_approval(
            project_id,
            checkpoint="profiles",
            status="waiting_profile_approval",
            payload={
                "character_profiles": [
                    asdict(item) for item in character_profiles
                ]
            },
            progress_callback=progress_callback,
        )
    character_profiles = _apply_profile_approval(
        character_profiles,
        profile_approval,
    )
    source_catalog = registry.all()
    user_evidence = _load_user_evidence(project_id)
    draft_output = _execute_step(
        project_id,
        step_id="draft",
        step_order=100,
        agent_id="writer",
        input_payload={
            "plan": asdict(plan),
            "character_names": [item.name for item in character_profiles],
            "source_ids": [item.source_id for item in source_catalog],
        },
        action=lambda: _draft_step_output(
            request,
            plan,
            research_briefs,
            character_profiles,
            source_catalog,
            user_evidence,
        ),
        progress_callback=progress_callback,
    )
    draft = _draft_from_dict(draft_output["draft"])

    review_output = _execute_step(
        project_id,
        step_id="review",
        step_order=110,
        agent_id="reviewer",
        input_payload={"draft": asdict(draft)},
        action=lambda: _review_step_output(
            request,
            plan,
            research_briefs,
            character_profiles,
            source_catalog,
            draft,
            user_evidence,
        ),
        progress_callback=progress_callback,
    )
    review = _review_from_dict(review_output["review"])

    current_draft = draft
    current_review = review
    start_round = int(project.get("rework_count", 0)) + 1
    for rework_round in range(start_round, MAX_REWORK_ROUNDS + 1):
        route = _select_rework_route(current_review)
        if route is None:
            break
        category, route_to, reason = route
        project_db.add_route_event(
            project_id,
            rework_round=rework_round,
            category=category,
            route_to=route_to,
            reason=reason,
            snapshot={
                "draft": asdict(current_draft),
                "review": asdict(current_review),
            },
        )
        project_db.update_project(
            project_id,
            status="running",
            current_step=f"rework_{rework_round}",
            rework_count=rework_round,
        )

        if category == "research":
            research_output = _execute_step(
                project_id,
                step_id=f"rework_{rework_round}_research",
                step_order=200 + rework_round * 10,
                agent_id="researcher",
                input_payload={"review": asdict(current_review)},
                action=lambda: _research_step_output(
                    plan,
                    selected_doc_ids,
                    registry,
                ),
                progress_callback=progress_callback,
                route_reason=reason,
            )
            research_briefs = [
                _research_brief_from_dict(item)
                for item in _as_list(research_output.get("research_briefs"))
                if isinstance(item, dict)
            ]
            registry = _SourceRegistry(
                [
                    _source_from_dict(item)
                    for item in _as_list(research_output.get("source_catalog"))
                    if isinstance(item, dict)
                ]
            )
            source_catalog = registry.all()
        elif category == "character":
            profiles_output = _execute_step(
                project_id,
                step_id=f"rework_{rework_round}_profiles",
                step_order=200 + rework_round * 10,
                agent_id="character_curator",
                input_payload={"review": asdict(current_review)},
                action=lambda: _profiles_rework_output(
                    plan,
                    selected_doc_ids,
                    registry,
                ),
                progress_callback=progress_callback,
                route_reason=reason,
            )
            character_profiles = [
                _character_profile_from_dict(item)
                for item in _as_list(
                    profiles_output.get("character_profiles")
                )
                if isinstance(item, dict)
            ]
            registry = _SourceRegistry(
                [
                    _source_from_dict(item)
                    for item in _as_list(
                        profiles_output.get("source_catalog")
                    )
                    if isinstance(item, dict)
                ]
            )
            source_catalog = registry.all()

        rework_output = _execute_step(
            project_id,
            step_id=f"rework_{rework_round}_write",
            step_order=201 + rework_round * 10,
            agent_id="writer",
            input_payload={
                "route_category": category,
                "review": asdict(current_review),
            },
            action=lambda: _revise_step_output(
                request,
                current_draft,
                current_review,
                plan,
                research_briefs,
                character_profiles,
                source_catalog,
                user_evidence,
            ),
            progress_callback=progress_callback,
            route_reason=reason,
        )
        current_draft = _draft_from_dict(rework_output["final_draft"])
        next_review_output = _execute_step(
            project_id,
            step_id=f"rework_{rework_round}_review",
            step_order=202 + rework_round * 10,
            agent_id="reviewer",
            input_payload={"draft": asdict(current_draft)},
            action=lambda: _review_step_output(
                request,
                plan,
                research_briefs,
                character_profiles,
                source_catalog,
                current_draft,
                user_evidence,
            ),
            progress_callback=progress_callback,
            route_reason=reason,
        )
        current_review = _review_from_dict(next_review_output["review"])

    remaining_route = _select_rework_route(current_review)
    manual_approval = _approval_resolution(project_id, "manual_intervention")
    if remaining_route is not None and manual_approval is None:
        return _pause_for_approval(
            project_id,
            checkpoint="manual_intervention",
            status="waiting_manual_intervention",
            payload={
                "draft": asdict(current_draft),
                "review": asdict(current_review),
                "route": {
                    "category": remaining_route[0],
                    "route_to": remaining_route[1],
                    "reason": remaining_route[2],
                },
            },
            progress_callback=progress_callback,
        )
    if manual_approval and manual_approval["status"] == "edited":
        patched = manual_approval["decision"].get("patches", {})
        raw_draft = patched.get("final_draft", patched)
        if isinstance(raw_draft, dict) and raw_draft:
            current_draft = _draft_from_dict(raw_draft)

    revise_output = _execute_step(
        project_id,
        step_id="final_revise",
        step_order=300,
        agent_id="writer",
        input_payload={
            "draft": asdict(current_draft),
            "review": asdict(current_review),
        },
        action=lambda: _revise_step_output(
            request,
            current_draft,
            current_review,
            plan,
            research_briefs,
            character_profiles,
            source_catalog,
            user_evidence,
        ),
        progress_callback=progress_callback,
    )
    final_draft = _draft_from_dict(revise_output["final_draft"])

    warnings: list[str] = []
    for profile in character_profiles:
        if profile.evidence_gaps:
            warnings.append(
                f"{profile.name}存在资料缺口：{'；'.join(profile.evidence_gaps)}"
            )
    unknown = _unknown_citations(final_draft, source_catalog, user_evidence)
    if unknown:
        warnings.append(f"终稿包含未知引用编号：{', '.join(unknown)}")
    if not final_draft.citations:
        warnings.append("终稿没有通过校验的正文引用。")
    warnings = _deduplicate(warnings)
    final_markdown = format_final_article_markdown(
        final_draft,
        source_catalog,
        user_evidence,
    )
    status = "completed_with_warnings" if warnings else "completed"
    project_db.update_project(
        project_id,
        status=status,
        current_step="",
        approval_checkpoint="",
        final_markdown=final_markdown,
        warnings=warnings,
        error_message="",
    )
    if progress_callback:
        progress_callback("workflow", status, "人物文章写作流程已完成")

    return _workflow_state(project_id)


def resume_writing_project(
    project_id: str,
    decision: ApprovalDecision,
    *,
    progress_callback: ProgressCallback | None = None,
) -> WorkflowState:
    project = project_db.get_project(project_id)
    if project is None:
        raise ValueError("写作项目不存在。")
    pending = project_db.get_pending_approval(project_id)
    if pending is None:
        raise ValueError("当前项目没有待处理审批。")
    if pending["checkpoint"] != decision.checkpoint:
        raise ValueError(
            f"当前等待 {pending['checkpoint']} 审批，不能提交 "
            f"{decision.checkpoint} 决策。"
        )
    added_evidence = project_db.add_user_evidence(
        project_id,
        checkpoint=decision.checkpoint,
        texts=decision.user_evidence,
    )
    decision_payload = {
        "action": decision.action,
        "checkpoint": decision.checkpoint,
        "patches": decision.patches,
        "user_evidence": added_evidence,
        "feedback": decision.feedback,
    }
    status_map = {
        "approve": "approved",
        "edit": "edited",
        "reject": "rejected",
    }
    project_db.decide_approval(
        pending["approval_id"],
        status=status_map[decision.action],
        decision=decision_payload,
    )
    if decision.action == "reject":
        minimum_order = {
            "plan": 10,
            "profiles": 20,
            "manual_intervention": 100,
        }[decision.checkpoint]
        project_db.reset_steps_from(project_id, minimum_order)
    project_db.update_project(
        project_id,
        status="running",
        current_step="resume",
        approval_checkpoint="",
        error_message="",
    )
    return run_writing_project(
        project_id,
        progress_callback=progress_callback,
    )


def retry_writing_project(
    project_id: str,
    *,
    progress_callback: ProgressCallback | None = None,
) -> WorkflowState:
    project = project_db.get_project(project_id)
    if project is None:
        raise ValueError("写作项目不存在。")
    if project["status"] not in {"failed", "running", "pending"}:
        raise ValueError("只有失败、中断或尚未执行的项目可以重试。")
    return run_writing_project(project_id, progress_callback=progress_callback)


def get_writing_project(project_id: str) -> dict[str, Any] | None:
    project = project_db.get_project(project_id)
    if project is None:
        return None
    project["steps"] = project_db.list_steps(project_id)
    project["approvals"] = project_db.list_approvals(project_id)
    project["pending_approval"] = project_db.get_pending_approval(project_id)
    project["user_evidence"] = project_db.list_user_evidence(project_id)
    project["route_events"] = project_db.list_route_events(project_id)
    project["metrics"] = project_db.project_metrics(project_id)
    return project


def list_writing_projects() -> list[dict[str, Any]]:
    return project_db.list_projects()


def delete_writing_project(project_id: str) -> bool:
    return project_db.delete_project(project_id)


def _plan_step_output(
    request: ArticleRequest,
    human_feedback: str = "",
) -> tuple[dict[str, Any], str]:
    plan = generate_writing_plan(request, human_feedback)
    return {"plan": asdict(plan)}, format_writing_plan_markdown(plan)


def _research_step_output(
    plan: WritingPlan,
    selected_doc_ids: list[str] | None,
    registry: _SourceRegistry,
) -> tuple[dict[str, Any], str]:
    branch_results: list[dict[str, Any]] = []
    briefs = run_research(
        plan,
        selected_doc_ids,
        registry,
        branch_results,
    )
    return (
        {
            "research_briefs": [asdict(item) for item in briefs],
            "source_catalog": [asdict(item) for item in registry.all()],
            "branch_results": branch_results,
        },
        format_research_briefs_markdown(briefs),
    )


def _character_step_output(
    character_name: str,
    plan: WritingPlan,
    selected_doc_ids: list[str] | None,
    registry: _SourceRegistry,
) -> tuple[dict[str, Any], str]:
    profile = generate_character_profile(
        character_name,
        plan,
        selected_doc_ids,
        registry,
    )
    return (
        {
            "character_profile": asdict(profile),
            "source_catalog": [asdict(item) for item in registry.all()],
        },
        format_character_profile_markdown(profile),
    )


def _draft_step_output(
    request: ArticleRequest,
    plan: WritingPlan,
    research_briefs: list[ResearchBrief],
    character_profiles: list[CharacterProfile],
    source_catalog: list[SourceSnippet],
    user_evidence: list[UserEvidence] | None = None,
) -> tuple[dict[str, Any], str]:
    draft = generate_draft(
        request,
        plan,
        research_briefs,
        character_profiles,
        source_catalog,
        user_evidence,
    )
    return {"draft": asdict(draft)}, format_draft_markdown(draft)


def _review_step_output(
    request: ArticleRequest,
    plan: WritingPlan,
    research_briefs: list[ResearchBrief],
    character_profiles: list[CharacterProfile],
    source_catalog: list[SourceSnippet],
    draft: DraftArticle,
    user_evidence: list[UserEvidence] | None = None,
) -> tuple[dict[str, Any], str]:
    review = review_draft(
        request,
        plan,
        research_briefs,
        character_profiles,
        source_catalog,
        draft,
        user_evidence,
    )
    return {"review": asdict(review)}, format_review_report_markdown(review)


def _revise_step_output(
    request: ArticleRequest,
    draft: DraftArticle,
    review: ReviewReport,
    plan: WritingPlan,
    research_briefs: list[ResearchBrief],
    character_profiles: list[CharacterProfile],
    source_catalog: list[SourceSnippet],
    user_evidence: list[UserEvidence] | None = None,
) -> tuple[dict[str, Any], str]:
    final_draft = revise_draft(
        request,
        draft,
        review,
        plan,
        research_briefs,
        character_profiles,
        source_catalog,
        user_evidence,
    )
    return {"final_draft": asdict(final_draft)}, format_draft_markdown(final_draft)


def format_writing_plan_markdown(plan: WritingPlan) -> str:
    lines = [
        "### WritingPlan",
        "",
        f"- 文章角度：{plan.angle}",
        f"- 核心论点：{plan.thesis}",
        f"- 主要人物：{'、'.join(plan.character_targets)}",
        "",
        "#### 提纲",
    ]
    for index, section in enumerate(plan.outline, start=1):
        points = "；".join(section.key_points) if section.key_points else "暂无"
        lines.append(
            f"{index}. **{section.title}**：{section.purpose}（要点：{points}）"
        )
    lines.extend(["", "#### 调研问题"])
    lines.extend(f"- {query}" for query in plan.research_queries)
    lines.extend(["", "#### 审核标准"])
    lines.extend(f"- {item}" for item in plan.review_criteria)
    return "\n".join(lines)


def format_research_briefs_markdown(briefs: list[ResearchBrief]) -> str:
    lines = ["### ResearchBrief[]", ""]
    for index, brief in enumerate(briefs, start=1):
        lines.extend([f"#### {index}. {brief.query}", "", "关键观点："])
        lines.extend(f"- {point}" for point in (brief.key_points or ["暂无"]))
        lines.append("来源片段：")
        for source in brief.sources:
            location = f"第 {source.page} 页" if source.page else source.heading
            suffix = f"（{location}）" if location else ""
            lines.append(
                f"- [{source.source_id}] {source.file_name}{suffix} "
                f"relevance={source.relevance:.2f}"
            )
        if brief.open_questions:
            lines.append("资料缺口：")
            lines.extend(f"- {question}" for question in brief.open_questions)
        lines.append("")
    return "\n".join(lines)


def format_character_profile_markdown(profile: CharacterProfile) -> str:
    lines = [
        f"### 人物档案：{profile.name}",
        "",
        f"**背景：** {profile.background}",
        "",
        "#### 时间线",
    ]
    lines.extend(f"- {item}" for item in (profile.timeline or ["暂无可靠资料"]))
    lines.extend(["", "#### 动机"])
    lines.extend(f"- {item}" for item in (profile.motivations or ["暂无可靠资料"]))
    lines.extend(["", "#### 冲突"])
    lines.extend(f"- {item}" for item in (profile.conflicts or ["暂无可靠资料"]))
    if profile.evidence_gaps:
        lines.extend(["", "#### 资料缺口"])
        lines.extend(f"- {item}" for item in profile.evidence_gaps)
    return "\n".join(lines)


def format_draft_markdown(draft: DraftArticle) -> str:
    citations = "、".join(f"[{item}]" for item in draft.citations) or "暂无有效引用"
    return (
        f"### {draft.title}\n\n"
        f"**摘要：** {draft.summary}\n\n"
        f"{draft.body_markdown}\n\n"
        f"**已用来源：** {citations}"
    )


def format_review_report_markdown(report: ReviewReport) -> str:
    lines = ["### ReviewReport", "", f"- 总分：{report.overall_score}", "", "#### 问题"]
    if report.issues:
        for issue in report.issues:
            lines.append(
                f"- [{issue.severity}] {issue.category}：{issue.message}；"
                f"建议：{issue.suggested_fix}；路由：{issue.route_to}"
            )
    else:
        lines.append("- 未发现明显问题")
    if report.missing_sources:
        lines.extend(["", "#### 缺失来源"])
        lines.extend(f"- {item}" for item in report.missing_sources)
    if report.revision_instructions:
        lines.extend(["", "#### 修订指令"])
        lines.extend(f"- {item}" for item in report.revision_instructions)
    return "\n".join(lines)


def _escape_table_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def format_final_article_markdown(
    draft: DraftArticle,
    source_catalog: list[SourceSnippet],
    user_evidence: list[UserEvidence] | None = None,
) -> str:
    valid_ids = set(draft.citations)
    cited_sources = [
        source for source in source_catalog if source.source_id in valid_ids
    ]
    cited_user_evidence = [
        evidence
        for evidence in (user_evidence or [])
        if evidence.evidence_id in valid_ids
    ]
    lines = [
        f"# {draft.title}",
        "",
        f"> {draft.summary}",
        "",
        draft.body_markdown.strip(),
        "",
        "## 来源",
        "",
    ]
    if not cited_sources and not cited_user_evidence:
        lines.append("本文没有通过校验的来源引用。")
        return "\n".join(lines)
    if cited_sources:
        lines.extend(
            [
                "| 编号 | 文件 | 位置 | 片段 |",
                "|---|---|---|---|",
            ]
        )
        for source in cited_sources:
            location_parts = []
            if source.page:
                location_parts.append(f"第 {source.page} 页")
            if source.heading:
                location_parts.append(source.heading)
            chunk_index = source.chunk_id.rsplit(":", 1)[-1]
            location_parts.append(f"片段 {chunk_index}")
            lines.append(
                f"| [{source.source_id}] | {_escape_table_cell(source.file_name)} | "
                f"{_escape_table_cell('，'.join(location_parts))} | "
                f"{_escape_table_cell(_clip_text(source.text, 180))} |"
            )
    if cited_user_evidence:
        lines.extend(
            [
                "",
                "### 用户补充证据",
                "",
                "| 编号 | 审批点 | 内容 |",
                "|---|---|---|",
            ]
        )
        for evidence in cited_user_evidence:
            lines.append(
                f"| [{evidence.evidence_id}] | {evidence.checkpoint} | "
                f"{_escape_table_cell(_clip_text(evidence.text, 180))} |"
            )
    return "\n".join(lines)
