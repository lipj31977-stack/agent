# 第4章：Router、Subagent 与 Handoff

## 原理

Router 选择最小 Agent 集合，Handoff 转移控制权。两者必须受确定性边界约束。

## 实现

- `AgentRouter` 根据资料、人物和审核需求生成路径；
- `RouterDecision` 保存理由与置信度；
- `HandoffGuard` 校验来源、目标、自循环和最大跳数；
- 现有工作流把 RouterDecision 保存为独立步骤。

## 实验

比较无人物、无资料、多人物任务的 Agent 路径；构造循环 handoff。

## 验收

禁止未知 Agent、自我 handoff 和超过 8 跳的路径。
