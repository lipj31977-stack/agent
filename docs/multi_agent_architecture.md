# 多 Agent 实践架构

## 目标

这个项目不以 Agent 数量为目标，而是验证五项工程能力：

1. 结构化交接；
2. 可持久化中断与恢复；
3. 人工审批和可追踪证据；
4. 审核驱动的动态返工；
5. 可重复评测和编排器对照。

## 状态流

```mermaid
flowchart TD
    A[ArticleRequest] --> B[总编辑]
    B --> C{计划审批}
    C -->|批准/编辑| D[调研 Agent]
    C -->|驳回| B
    D --> E[人物档案 Agent]
    E --> F{人物档案审批}
    F -->|批准/编辑| G[写作 Agent]
    F -->|驳回| D
    G --> H[审核 Agent]
    H -->|research| D
    H -->|character| E
    H -->|writing/citation| G
    H -->|通过| I[最终修订]
    H -->|两轮未通过| J{人工处理}
    J --> I
```

## 证据边界

- `[S1]`：来自 Chroma 检索片段，可追踪到文件、页码、章节和 chunk；
- `[U1]`：来自人工审批时补充的事实，保存补充时间和审批点；
- 未知编号不得进入最终来源表；
- 模型常识不能直接作为人物事实。

## 对照实验

| 模式 | 编排方式 | 审批恢复 | 主要用途 |
|---|---|---|---|
| custom | 自研 SQLite 状态机 | 项目审批表 | 理解底层机制 |
| langgraph | StateGraph + SqliteSaver + interrupt | LangGraph checkpoint | 框架对照 |
| single_agent | 一次检索与一次生成 | 无 | 成本和质量基线 |

固定评测案例和项目运行指标在 Streamlit“评测”页展示。

## 高级协作运行时

```text
Router
  ├─ ParallelRunner → 调研分支 → 确定性合并
  ├─ ParallelRunner → 人物分支 → 确定性合并
  ├─ ToolRegistry → 权限 / 参数 / 调用上限
  ├─ MemoryStore → 人工批准的跨项目记忆
  ├─ Conflict Arbiter → 证据权重 / 保留争议
  └─ BudgetTracker → 调用 / 耗时 / 并发边界
```

Agent 子图只能读写协议允许的状态字段。后台执行器通过持久化事件向 Streamlit 或
FastAPI 客户端报告进度；相同幂等键不会重复创建任务。

## 部署边界

本地实践默认使用 SQLite 和进程内线程池。Docker Compose 同时提供 PostgreSQL 和
Redis，作为后续替换状态存储与任务队列的基础设施；当前版本不宣称已经完成多节点
分布式一致性。
