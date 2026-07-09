# 第2章：Agent 子图

## 原理

子图拥有私有状态，只把契约允许的字段交回父图，减少上下文污染和模块耦合。

## 实现

- `FunctionSubgraph` 显式声明输入/输出字段；
- `SubgraphRegistry` 负责注册和调用；
- LangGraph 示例通过 `Send` 创建隔离分支；
- 支持 `per_invocation`、`per_thread`、`stateless` 三种持久化语义。

## 实验

尝试让调研子图写入未授权字段，确认协议拒绝；比较同一子图有无跨线程状态。

## 验收

子图失败不污染父状态；父图只收到允许字段；并行子图输出可以 fan-in。
