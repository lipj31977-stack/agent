from __future__ import annotations

from .definitions import get_agent_definition, list_agent_definitions
from .schemas import ArticleRequest, WorkflowBlueprint, WorkflowStep


def build_workflow_blueprint(request: ArticleRequest) -> WorkflowBlueprint:
    steps: list[WorkflowStep] = [
        WorkflowStep(
            step_id="plan",
            agent_id="chief_editor",
            description="拆解选题，生成文章角度、提纲、调研问题、人物列表、插图位和审核标准。",
            required_inputs=["ArticleRequest"],
            expected_outputs=["WritingPlan"],
        ),
        WorkflowStep(
            step_id="research",
            agent_id="researcher",
            description="调用本地 RAG 检索资料，整理关键事实、观点、来源和资料缺口。",
            required_inputs=["WritingPlan.research_queries", "selected_doc_ids"],
            expected_outputs=["ResearchBrief[]"],
        ),
    ]

    for index, character in enumerate(request.major_characters, start=1):
        steps.append(
            WorkflowStep(
                step_id=f"character_{index}",
                agent_id="character_curator",
                description=f"为主要人物“{character}”建立独立人物档案。",
                required_inputs=["character_name", "WritingPlan", "RAG retrieved contexts"],
                expected_outputs=["CharacterProfile"],
            )
        )

    steps.extend(
        [
            WorkflowStep(
                step_id="draft",
                agent_id="writer",
                description="根据写作计划、调研简报和人物档案生成文章初稿。",
                required_inputs=["WritingPlan", "ResearchBrief[]", "CharacterProfile[]"],
                expected_outputs=["DraftArticle"],
            ),
            WorkflowStep(
                step_id="illustrations",
                agent_id="illustrator",
                description="根据文章结构生成插图方案和图片生成 prompt。",
                required_inputs=["WritingPlan.illustration_slots", "DraftArticle", "ResearchBrief[]"],
                expected_outputs=["IllustrationBrief[]"],
            ),
            WorkflowStep(
                step_id="review",
                agent_id="reviewer",
                description="审核事实、结构、人物一致性、引用、语言风格和插图风险。",
                required_inputs=["WritingPlan", "ResearchBrief[]", "CharacterProfile[]", "DraftArticle", "IllustrationBrief[]"],
                expected_outputs=["ReviewReport"],
            ),
            WorkflowStep(
                step_id="revise",
                agent_id="writer",
                description="根据审核报告修订文章，生成最终 Markdown 版本。",
                required_inputs=["DraftArticle", "ReviewReport"],
                expected_outputs=["DraftArticle"],
            ),
        ]
    )

    agent_ids: list[str] = []
    for step in steps:
        if step.agent_id not in agent_ids:
            agent_ids.append(step.agent_id)

    return WorkflowBlueprint(request=request, steps=steps, agent_ids=agent_ids)


def format_workflow_blueprint_markdown(blueprint: WorkflowBlueprint) -> str:
    lines = [
        "# 写作 Agent 工作流蓝图",
        "",
        f"- 主题：{blueprint.request.topic}",
        f"- 类型：{blueprint.request.article_type}",
        f"- 受众：{blueprint.request.audience}",
        f"- 风格：{blueprint.request.style}",
        f"- 目标字数：{blueprint.request.word_count}",
        "",
        "## Agent 列表",
        "",
    ]

    for agent_id in blueprint.agent_ids:
        agent = get_agent_definition(agent_id)
        lines.extend(
            [
                f"### {agent.name}",
                "",
                f"- ID：`{agent.agent_id}`",
                f"- 职责：{agent.responsibility}",
                f"- 工具：{', '.join(agent.tools) if agent.tools else '无'}",
                "",
            ]
        )

    lines.extend(["## 执行步骤", ""])
    for index, step in enumerate(blueprint.steps, start=1):
        agent = get_agent_definition(step.agent_id)
        lines.extend(
            [
                f"{index}. `{step.step_id}` - {agent.name}",
                f"   - 任务：{step.description}",
                f"   - 输入：{', '.join(step.required_inputs)}",
                f"   - 输出：{', '.join(step.expected_outputs)}",
            ]
        )

    return "\n".join(lines)


def format_agent_registry_markdown() -> str:
    lines = ["# 写作 Agent 定义", ""]
    for agent in list_agent_definitions():
        lines.extend(
            [
                f"## {agent.name}",
                "",
                f"- ID：`{agent.agent_id}`",
                f"- 职责：{agent.responsibility}",
                f"- 输入：{', '.join(agent.inputs)}",
                f"- 输出：{', '.join(agent.outputs)}",
                f"- 工具：{', '.join(agent.tools) if agent.tools else '无'}",
                f"- 交接给：{', '.join(agent.handoff_to) if agent.handoff_to else '无'}",
                f"- 常见失败模式：{', '.join(agent.failure_modes)}",
                "",
            ]
        )
    return "\n".join(lines)
