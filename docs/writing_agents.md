# 写作 Agent 第一版定义

当前版本实现可执行、可恢复的人物写作状态机。主流程保持可解释，审核结果可以动态路由返工；每一步输出都会持久化，失败后复用已完成步骤。

## Agent 列表

| Agent | 主要职责 | 是否调用 RAG |
|---|---|---|
| 总编辑 Agent | 拆解主题、生成写作计划、定义审核标准 | 可选 |
| 调研 Agent | 从本地资料库检索证据，整理资料简报 | 是 |
| 人物档案 Agent | 为每个主要人物建立独立档案 | 是 |
| 写作 Agent | 根据计划、资料、人物档案写初稿和修订稿 | 否，优先使用上游资料 |
| 插图 Agent | 已定义但本期不执行 | 否 |
| 审核 Agent | 检查事实、结构、人物一致性、引用和风格 | 否 |

## 推荐执行顺序

```text
ArticleRequest
  ↓
总编辑 Agent：WritingPlan
  ↓ 人工审批/编辑
  ↓
调研 Agent：ResearchBrief[]
  ↓
人物档案 Agent：CharacterProfile[]
  ↓ 人工审批/编辑
  ↓
写作 Agent：DraftArticle
  ↓
审核 Agent：ReviewReport
  ↓ 按问题类型路由，最多两轮
  ↓
写作 Agent：最终修订稿
```

## 为什么先定义契约

第一次做多 agent 项目时，最容易失败的地方不是“agent 不够多”，而是每个 agent 的输入输出不清楚。这个版本先把所有交接格式固定下来：

- `ArticleRequest`：用户写作需求；
- `WritingPlan`：总编辑输出的写作计划；
- `ResearchBrief`：调研输出的资料简报；
- `CharacterProfile`：人物档案；
- `DraftArticle`：文章初稿或终稿；
- `ReviewReport`：审核报告。

这些定义在 `src/writing_agents/schemas.py` 中。

## 证据与恢复规则

- 检索片段在项目内获得稳定的 `S1`、`S2` 等编号；
- 正文只能引用来源目录中存在的编号；
- 人物背景、时间线、动机和冲突没有资料时必须留空或标为资料缺口；
- 项目和步骤分别写入 `writing_projects`、`writing_steps`；
- 失败或中断后从未完成步骤继续，已完成步骤不重复调用模型。
- 用户补充事实使用 `[U编号]`，本地资料继续使用 `[S编号]`；
- 审核问题路由到调研、人物或写作 Agent，两轮未解决则暂停等待人工处理。

## 编排器对照

- `CustomOrchestrator` 直接驱动项目自研状态机；
- `LangGraphOrchestrator` 使用 `thread_id`、SQLite checkpointer 和 `interrupt()`；
- `SingleAgentOrchestrator` 提供成本和质量基线；
- 三者共享 `ArticleRequest`、`ApprovalDecision`、`WorkflowState` 和评测指标。
