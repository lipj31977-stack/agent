# 写作 Agent 第一版定义

当前版本只定义 agent 的职责、输入输出和执行顺序，不引入复杂自治协作。这样做的目的是让系统先变成稳定的“写作工作流”，后续再逐步升级成真正的多 agent 协作。

## Agent 列表

| Agent | 主要职责 | 是否调用 RAG |
|---|---|---|
| 总编辑 Agent | 拆解主题、生成写作计划、定义审核标准 | 可选 |
| 调研 Agent | 从本地资料库检索证据，整理资料简报 | 是 |
| 人物档案 Agent | 为每个主要人物建立独立档案 | 是 |
| 写作 Agent | 根据计划、资料、人物档案写初稿和修订稿 | 否，优先使用上游资料 |
| 插图 Agent | 生成插图方案和图片 prompt | 可选 |
| 审核 Agent | 检查事实、结构、引用、风格和插图风险 | 可选 |

## 推荐执行顺序

```text
ArticleRequest
  ↓
总编辑 Agent：WritingPlan
  ↓
调研 Agent：ResearchBrief[]
  ↓
人物档案 Agent：CharacterProfile[]
  ↓
写作 Agent：DraftArticle
  ↓
插图 Agent：IllustrationBrief[]
  ↓
审核 Agent：ReviewReport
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
- `IllustrationBrief`：插图方案；
- `ReviewReport`：审核报告。

这些定义在 `src/writing_agents/schemas.py` 中。

## 下一步

下一步可以把总编辑 Agent 接入 Qwen，让它根据用户输入自动生成 `WritingPlan`。然后再让调研 Agent 调用现有 RAG 检索函数，生成 `ResearchBrief`。
