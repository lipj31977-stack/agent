from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

from src.config import get_settings
from src.qwen_client import generate_json
from src.rag_service import retrieve_context

from .definitions import get_agent_definition
from .schemas import (
    ArticleRequest,
    CharacterProfile,
    DraftArticle,
    OutlineSection,
    ResearchBrief,
    ReviewIssue,
    ReviewReport,
    SourceSnippet,
    WritingPlan,
)


@dataclass(frozen=True)
class AgentRunRecord:
    agent_id: str
    agent_name: str
    status: str
    inputs: list[str]
    outputs: list[str]
    tools: list[str]
    failure_modes: list[str]
    result_markdown: str
    error_message: str = ""


@dataclass(frozen=True)
class WritingWorkflowResult:
    request: ArticleRequest
    plan: WritingPlan
    research_briefs: list[ResearchBrief]
    draft: DraftArticle
    review: ReviewReport
    final_draft: DraftArticle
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


def _request_payload(request: ArticleRequest) -> dict[str, Any]:
    return asdict(request)


def _plan_payload(plan: WritingPlan) -> dict[str, Any]:
    return asdict(plan)


def _research_payload(research_briefs: list[ResearchBrief]) -> list[dict[str, Any]]:
    return [asdict(brief) for brief in research_briefs]


def _source_from_context(context: dict[str, Any]) -> SourceSnippet:
    metadata = context.get("metadata", {})
    return SourceSnippet(
        file_name=_as_text(metadata.get("file_name"), context.get("source", "未知来源")),
        text=_clip_text(_as_text(context.get("text")), 700),
        page=_as_int(metadata.get("page"), 0),
        heading=_as_text(metadata.get("heading")),
        relevance=float(context.get("relevance", 0.0) or 0.0),
    )


def _normalize_outline(raw_outline: Any) -> list[OutlineSection]:
    outline: list[OutlineSection] = []
    for item in _as_list(raw_outline):
        if isinstance(item, dict):
            title = _as_text(item.get("title") or item.get("标题"), "未命名章节")
            purpose = _as_text(item.get("purpose") or item.get("作用"), "说明本章节要解决的问题。")
            key_points = _as_text_list(item.get("key_points") or item.get("要点"))
        else:
            title = _as_text(item, "未命名章节")
            purpose = "围绕文章主题展开。"
            key_points = []
        outline.append(OutlineSection(title=title, purpose=purpose, key_points=key_points))
    return outline


def _normalize_writing_plan(payload: dict[str, Any], request: ArticleRequest) -> WritingPlan:
    outline = _normalize_outline(payload.get("outline") or payload.get("sections"))
    if not outline:
        outline = [
            OutlineSection("问题背景", "说明为什么这个主题值得写。"),
            OutlineSection("核心方法", "解释文章的主要论点和步骤。"),
            OutlineSection("落地建议", "给读者可执行的行动建议。"),
        ]

    research_queries = _as_text_list(
        payload.get("research_queries")
        or payload.get("queries")
        or payload.get("调研问题")
    )
    while len(research_queries) < 3:
        fallback_index = len(research_queries) + 1
        research_queries.append(f"{request.topic} 的关键依据问题 {fallback_index}")

    character_targets = _as_text_list(
        payload.get("character_targets") or payload.get("characters")
    )
    if request.major_characters:
        character_targets = list(dict.fromkeys([*character_targets, *request.major_characters]))

    return WritingPlan(
        angle=_as_text(payload.get("angle") or payload.get("文章角度"), f"面向{request.audience}解释{request.topic}"),
        thesis=_as_text(payload.get("thesis") or payload.get("核心论点"), f"{request.topic} 需要通过清晰流程和可靠资料来展开。"),
        outline=outline,
        research_queries=research_queries[:8],
        character_targets=character_targets,
        illustration_slots=_as_text_list(payload.get("illustration_slots") or payload.get("插图位置")),
        review_criteria=_as_text_list(payload.get("review_criteria") or payload.get("审核标准"))
        or ["事实必须有资料依据", "结构完整", "引用可追踪", "语言符合目标读者"],
    )


def _normalize_research_brief(
    query: str,
    payload: dict[str, Any],
    contexts: list[dict[str, Any]],
) -> ResearchBrief:
    sources = [_source_from_context(context) for context in contexts]
    key_points = _as_text_list(payload.get("key_points") or payload.get("关键观点"))
    if not key_points and contexts:
        key_points = [f"资料片段显示：{_clip_text(context['text'], 120)}" for context in contexts[:3]]
    open_questions = _as_text_list(payload.get("open_questions") or payload.get("资料缺口"))
    if not contexts:
        open_questions.append("本地资料库没有检索到足够相关的片段。")
    return ResearchBrief(
        query=query,
        key_points=key_points,
        sources=sources,
        open_questions=list(dict.fromkeys(open_questions)),
    )


def _normalize_draft(payload: dict[str, Any], plan: WritingPlan) -> DraftArticle:
    body = _as_text(payload.get("body_markdown") or payload.get("body") or payload.get("正文"))
    if not body:
        sections = "\n\n".join(f"## {section.title}\n\n{section.purpose}" for section in plan.outline)
        body = f"# {_as_text(payload.get('title'), '文章初稿')}\n\n{sections}"
    return DraftArticle(
        title=_as_text(payload.get("title") or payload.get("标题"), plan.outline[0].title if plan.outline else "文章初稿"),
        summary=_as_text(payload.get("summary") or payload.get("摘要"), plan.thesis),
        body_markdown=body,
        citations=_as_text_list(payload.get("citations") or payload.get("引用")),
    )


def _normalize_review(payload: dict[str, Any], draft: DraftArticle) -> ReviewReport:
    issues: list[ReviewIssue] = []
    for item in _as_list(payload.get("issues") or payload.get("问题")):
        if isinstance(item, dict):
            issues.append(
                ReviewIssue(
                    severity=_as_text(item.get("severity") or item.get("严重程度"), "medium"),
                    category=_as_text(item.get("category") or item.get("类别"), "quality"),
                    message=_as_text(item.get("message") or item.get("问题描述"), "需要补充说明。"),
                    suggested_fix=_as_text(item.get("suggested_fix") or item.get("修改建议"), "补充依据并修改表述。"),
                )
            )
        elif _as_text(item):
            issues.append(
                ReviewIssue(
                    severity="medium",
                    category="quality",
                    message=_as_text(item),
                    suggested_fix="根据问题补充资料或调整表达。",
                )
            )

    if not draft.citations:
        issues.append(
            ReviewIssue(
                severity="high",
                category="citation",
                message="草稿没有显式 citations 字段。",
                suggested_fix="在正文关键结论后补充引用编号，并在 citations 中列出来源。",
            )
        )

    return ReviewReport(
        overall_score=max(0, min(100, _as_int(payload.get("overall_score") or payload.get("score"), 70))),
        issues=issues,
        missing_sources=_as_text_list(payload.get("missing_sources") or payload.get("缺失来源")),
        revision_instructions=_as_text_list(payload.get("revision_instructions") or payload.get("修订指令"))
        or [issue.suggested_fix for issue in issues],
    )


def _record(
    agent_id: str,
    *,
    status: str,
    result_markdown: str,
    error_message: str = "",
) -> AgentRunRecord:
    agent = get_agent_definition(agent_id)
    return AgentRunRecord(
        agent_id=agent.agent_id,
        agent_name=agent.name,
        status=status,
        inputs=list(agent.inputs),
        outputs=list(agent.outputs),
        tools=list(agent.tools),
        failure_modes=list(agent.failure_modes),
        result_markdown=result_markdown,
        error_message=error_message,
    )


def generate_writing_plan(request: ArticleRequest) -> WritingPlan:
    agent = get_agent_definition("chief_editor")
    payload = generate_json(
        system_prompt=agent.system_prompt,
        user_prompt=(
            "请根据 ArticleRequest 生成 WritingPlan JSON。\n"
            "JSON 字段必须包含：angle, thesis, outline, research_queries, "
            "character_targets, illustration_slots, review_criteria。\n"
            "outline 中每项包含 title, purpose, key_points。\n\n"
            f"ArticleRequest:\n{_json(_request_payload(request))}"
        ),
    )
    return _normalize_writing_plan(payload, request)


def run_research(
    plan: WritingPlan,
    selected_doc_ids: list[str] | None = None,
) -> list[ResearchBrief]:
    agent = get_agent_definition("researcher")
    settings = get_settings()
    briefs: list[ResearchBrief] = []

    for query in plan.research_queries:
        contexts = retrieve_context(
            query,
            top_k=settings.top_k,
            max_distance=settings.max_distance,
            selected_doc_ids=selected_doc_ids,
        )
        context_payload = [
            {
                "source": context["source"],
                "text": _clip_text(context["text"], 900),
                "relevance": context.get("relevance", 0.0),
            }
            for context in contexts
        ]
        if contexts:
            payload = generate_json(
                system_prompt=agent.system_prompt,
                user_prompt=(
                    "请基于 RAG retrieved contexts 生成 ResearchBrief JSON。\n"
                    "JSON 字段必须包含：key_points, open_questions。\n"
                    "key_points 必须只来自给定资料片段，不要编造。\n\n"
                    f"query:\n{query}\n\n"
                    f"contexts:\n{_json(context_payload)}"
                ),
            )
        else:
            payload = {"key_points": [], "open_questions": ["没有检索到相关资料。"]}
        briefs.append(_normalize_research_brief(query, payload, contexts))

    return briefs


def generate_draft(
    plan: WritingPlan,
    research_briefs: list[ResearchBrief],
    character_profiles: list[CharacterProfile] | None = None,
) -> DraftArticle:
    agent = get_agent_definition("writer")
    payload = generate_json(
        system_prompt=agent.system_prompt,
        user_prompt=(
            "请根据 WritingPlan、ResearchBrief[] 和 CharacterProfile[] 生成 DraftArticle JSON。\n"
            "JSON 字段必须包含：title, summary, body_markdown, citations。\n"
            "正文必须是 Markdown。具体事实只能来自 ResearchBrief sources，关键结论要保留 [来源] 线索。\n\n"
            f"WritingPlan:\n{_json(_plan_payload(plan))}\n\n"
            f"ResearchBrief[]:\n{_json(_research_payload(research_briefs))}\n\n"
            f"CharacterProfile[]:\n{_json([asdict(profile) for profile in (character_profiles or [])])}"
        ),
    )
    return _normalize_draft(payload, plan)


def review_draft(
    plan: WritingPlan,
    research_briefs: list[ResearchBrief],
    draft: DraftArticle,
) -> ReviewReport:
    agent = get_agent_definition("reviewer")
    payload = generate_json(
        system_prompt=agent.system_prompt,
        user_prompt=(
            "请审核 DraftArticle，输出 ReviewReport JSON。\n"
            "JSON 字段必须包含：overall_score, issues, missing_sources, revision_instructions。\n"
            "issues 中每项包含 severity, category, message, suggested_fix。\n\n"
            f"WritingPlan:\n{_json(_plan_payload(plan))}\n\n"
            f"ResearchBrief[]:\n{_json(_research_payload(research_briefs))}\n\n"
            f"DraftArticle:\n{_json(asdict(draft))}"
        ),
    )
    return _normalize_review(payload, draft)


def revise_draft(
    draft: DraftArticle,
    review_report: ReviewReport,
    plan: WritingPlan,
    research_briefs: list[ResearchBrief],
) -> DraftArticle:
    agent = get_agent_definition("writer")
    payload = generate_json(
        system_prompt=agent.system_prompt,
        user_prompt=(
            "请根据 ReviewReport 修订 DraftArticle，输出新的 DraftArticle JSON。\n"
            "JSON 字段必须包含：title, summary, body_markdown, citations。\n"
            "只能修正结构、引用、表达和缺失说明，不要新增没有来源的事实。\n\n"
            f"WritingPlan:\n{_json(_plan_payload(plan))}\n\n"
            f"ResearchBrief[]:\n{_json(_research_payload(research_briefs))}\n\n"
            f"Original DraftArticle:\n{_json(asdict(draft))}\n\n"
            f"ReviewReport:\n{_json(asdict(review_report))}"
        ),
    )
    return _normalize_draft(payload, plan)


def run_writing_workflow(request: ArticleRequest) -> WritingWorkflowResult:
    records: list[AgentRunRecord] = []

    plan = generate_writing_plan(request)
    records.append(
        _record(
            "chief_editor",
            status="完成",
            result_markdown=format_writing_plan_markdown(plan),
        )
    )

    research_briefs = run_research(plan, selected_doc_ids=request.selected_doc_ids)
    records.append(
        _record(
            "researcher",
            status="完成",
            result_markdown=format_research_briefs_markdown(research_briefs),
        )
    )

    draft = generate_draft(plan, research_briefs, character_profiles=[])
    records.append(
        _record(
            "writer",
            status="初稿完成",
            result_markdown=format_draft_markdown(draft),
        )
    )

    review = review_draft(plan, research_briefs, draft)
    records.append(
        _record(
            "reviewer",
            status="完成",
            result_markdown=format_review_report_markdown(review),
        )
    )

    final_draft = revise_draft(draft, review, plan, research_briefs)
    records.append(
        _record(
            "writer",
            status="修订完成",
            result_markdown=format_draft_markdown(final_draft),
        )
    )

    return WritingWorkflowResult(
        request=request,
        plan=plan,
        research_briefs=research_briefs,
        draft=draft,
        review=review,
        final_draft=final_draft,
        records=records,
    )


def format_writing_plan_markdown(plan: WritingPlan) -> str:
    lines = [
        "### WritingPlan",
        "",
        f"- 文章角度：{plan.angle}",
        f"- 核心论点：{plan.thesis}",
        "",
        "#### 提纲",
    ]
    for index, section in enumerate(plan.outline, start=1):
        points = "；".join(section.key_points) if section.key_points else "暂无"
        lines.append(f"{index}. **{section.title}**：{section.purpose}（要点：{points}）")
    lines.extend(["", "#### 调研问题"])
    lines.extend(f"- {query}" for query in plan.research_queries)
    if plan.review_criteria:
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
            lines.append(f"- {source.file_name}{suffix} relevance={source.relevance:.2f}")
        if brief.open_questions:
            lines.append("资料缺口：")
            lines.extend(f"- {question}" for question in brief.open_questions)
        lines.append("")
    return "\n".join(lines)


def format_draft_markdown(draft: DraftArticle) -> str:
    citations = "\n".join(f"- {item}" for item in draft.citations) or "- 暂无显式引用"
    return (
        f"### {draft.title}\n\n"
        f"**摘要：** {draft.summary}\n\n"
        f"{draft.body_markdown}\n\n"
        f"#### Citations\n{citations}"
    )


def format_review_report_markdown(report: ReviewReport) -> str:
    lines = ["### ReviewReport", "", f"- 总分：{report.overall_score}", "", "#### 问题"]
    if report.issues:
        for issue in report.issues:
            lines.append(
                f"- [{issue.severity}] {issue.category}：{issue.message}；建议：{issue.suggested_fix}"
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
