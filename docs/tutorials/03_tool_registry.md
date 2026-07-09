# 第3章：工具注册与自主选择

## 原理

Agent 负责提出工具意图，权限层负责验证工具、参数和调用次数。模型不能直接绕过工具层访问系统。

## 实现

- `ToolDefinition` 描述名称、输入和允许 Agent；
- `ToolPermission` 限制工具集合和调用上限；
- `ToolRegistry.call()` 校验签名和权限；
- `ToolCallRecord` 保存输入、输出、耗时和错误；
- 默认工具包括 RAG、资料列表和引用校验。

## 实验

让 writer 调用 RAG 工具、researcher 超额调用同一工具，观察拒绝记录。

## 验收

未授权调用失败但不执行 handler；所有调用都有审计记录。
