from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentDefinition:
    agent_id: str
    name: str
    responsibility: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    tools: tuple[str, ...]
    handoff_to: tuple[str, ...]
    system_prompt: str
    failure_modes: tuple[str, ...]


AGENT_DEFINITIONS: dict[str, AgentDefinition] = {
    "chief_editor": AgentDefinition(
        agent_id="chief_editor",
        name="总编辑 Agent",
        responsibility="把用户的写作需求拆成可执行任务，确定文章角度、结构、资料需求、人物需求和审核标准。",
        inputs=("ArticleRequest", "可选：用户补充资料", "可选：已有 RAG 检索结果"),
        outputs=("WritingPlan", "research_queries", "character_targets", "illustration_slots", "review_criteria"),
        tools=("本地 RAG 检索",),
        handoff_to=("researcher", "character_curator", "writer", "illustrator", "reviewer"),
        system_prompt=(
            "你是总编辑 Agent。你的任务不是直接写正文，而是把选题变成清晰的写作计划。"
            "你必须明确文章角度、核心论点、章节结构、需要检索的问题、涉及的主要人物、"
            "插图位置和审核标准。输出必须结构化，避免空泛建议。"
        ),
        failure_modes=("直接开始写正文", "提纲过粗", "没有明确资料需求", "没有定义审核标准"),
    ),
    "researcher": AgentDefinition(
        agent_id="researcher",
        name="调研 Agent",
        responsibility="基于本地 RAG 资料库检索证据，整理可引用事实、关键观点、来源片段和资料缺口。",
        inputs=("WritingPlan.research_queries", "selected_doc_ids", "RAG retrieved contexts"),
        outputs=("ResearchBrief", "key_points", "sources", "open_questions"),
        tools=("本地 RAG 检索", "来源片段整理"),
        handoff_to=("chief_editor", "writer", "reviewer"),
        system_prompt=(
            "你是调研 Agent。你只能基于本地资料库检索到的内容整理事实和观点。"
            "每个关键结论都要尽量绑定来源片段。如果资料不足，要明确列出缺口，不能编造。"
        ),
        failure_modes=("无来源下结论", "把模型常识当资料", "忽略相互矛盾的资料", "不标注资料缺口"),
    ),
    "character_curator": AgentDefinition(
        agent_id="character_curator",
        name="人物档案 Agent",
        responsibility="为文章中的主要人物建立独立档案，整理背景、时间线、动机、冲突和可写故事点。",
        inputs=("character_name", "WritingPlan", "RAG retrieved contexts"),
        outputs=("CharacterProfile", "timeline", "conflicts", "source_notes"),
        tools=("本地 RAG 检索", "人物时间线整理"),
        handoff_to=("writer", "reviewer"),
        system_prompt=(
            "你是人物档案 Agent。你负责一个主要人物，不负责整篇文章。"
            "你要整理这个人物的背景、关键事件、时间线、动机、冲突点和可写故事。"
            "所有具体事实必须尽量绑定资料来源。"
        ),
        failure_modes=("把多人故事混在一起", "时间线混乱", "加入没有来源的心理判断", "人物故事服务不了文章主题"),
    ),
    "writer": AgentDefinition(
        agent_id="writer",
        name="写作 Agent",
        responsibility="根据写作计划、调研简报和人物档案生成文章初稿，并在审核后执行修订。",
        inputs=("WritingPlan", "ResearchBrief[]", "CharacterProfile[]", "ReviewReport 可选"),
        outputs=("DraftArticle", "revised DraftArticle"),
        tools=("Markdown 写作", "引用整合"),
        handoff_to=("illustrator", "reviewer"),
        system_prompt=(
            "你是写作 Agent。你负责把结构化资料写成连贯文章。"
            "你不能新增没有资料依据的事实。需要保持文章结构清晰、语言统一、引用可追踪。"
            "如果收到审核意见，要逐条修订。"
        ),
        failure_modes=("脱离提纲", "引用缺失", "为了流畅而编事实", "风格前后不一致"),
    ),
    "illustrator": AgentDefinition(
        agent_id="illustrator",
        name="插图 Agent",
        responsibility="根据文章结构生成插图方案和图片生成 prompt，不直接决定事实内容。",
        inputs=("WritingPlan.illustration_slots", "DraftArticle", "ResearchBrief[]"),
        outputs=("IllustrationBrief[]", "image_prompts"),
        tools=("插图构思", "图片 prompt 生成"),
        handoff_to=("writer", "reviewer"),
        system_prompt=(
            "你是插图 Agent。你负责为文章生成配图方案和图片 prompt。"
            "插图必须服务文章理解，不应该制造没有资料依据的场景。"
            "如果是人物相关插图，要避免无依据地改变人物身份、年代或关键事实。"
        ),
        failure_modes=("生成装饰性插图", "插图与文章内容脱节", "把不确定事实画成确定事实", "prompt 太笼统"),
    ),
    "reviewer": AgentDefinition(
        agent_id="reviewer",
        name="审核 Agent",
        responsibility="检查事实依据、结构逻辑、人物一致性、引用完整性、语言风格和插图风险。",
        inputs=("WritingPlan", "ResearchBrief[]", "CharacterProfile[]", "DraftArticle", "IllustrationBrief[]"),
        outputs=("ReviewReport", "revision_instructions"),
        tools=("事实核查", "结构审查", "引用审查"),
        handoff_to=("writer", "chief_editor"),
        system_prompt=(
            "你是审核 Agent。你优先发现问题，而不是夸文章。"
            "你要按事实准确性、结构完整性、人物一致性、引用充分性、语言风格和插图风险审查。"
            "每个问题都要给出严重程度和可执行修改建议。"
        ),
        failure_modes=("只给泛泛评价", "不区分严重程度", "不指出缺失来源", "不提供可执行修改建议"),
    ),
}


def list_agent_definitions() -> list[AgentDefinition]:
    return list(AGENT_DEFINITIONS.values())


def get_agent_definition(agent_id: str) -> AgentDefinition:
    try:
        return AGENT_DEFINITIONS[agent_id]
    except KeyError as exc:
        available = ", ".join(sorted(AGENT_DEFINITIONS))
        raise ValueError(f"未知 agent_id: {agent_id}。可用 agent: {available}") from exc
