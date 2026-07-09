# 多 Agent 进阶教程

本目录以当前人物写作项目为贯穿案例。每章包含学习目标、实现入口、实验、验收和复盘问题。

| 章 | 主题 | 核心实现 |
|---|---|---|
| 01 | 并行 Agent | `advanced/parallel.py` |
| 02 | Agent 子图 | `advanced/subgraphs.py`、`langgraph_subgraphs.py` |
| 03 | 工具注册 | `advanced/tools.py` |
| 04 | Router 与 Handoff | `advanced/router.py` |
| 05 | 长短期记忆 | `advanced/memory.py` |
| 06 | 来源冲突仲裁 | `advanced/conflicts.py` |
| 07 | 执行预算 | `advanced/budget.py` |
| 08 | Agent 协议与上下文 | `advanced/context.py` |
| 09 | 真实评测 | `evaluation.py`、`evaluation_cases.json` |
| 10 | 故障注入 | `faults.py` |
| 11 | 事件流与后台任务 | `events.py`、`background.py`、`api.py` |
| 12 | 部署 | `Dockerfile`、`docker-compose.yml` |

推荐逐章完成实验并运行 `pytest -q`，章节完成后再建立 Git 标签。
