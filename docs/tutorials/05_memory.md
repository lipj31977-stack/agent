# 第5章：短期与长期记忆

## 原理

Checkpoint 保存单项目状态；Memory Store 保存跨项目偏好。事实、推测和偏好不能混为一种记忆。

## 实现

- `MemoryItem` 包含 namespace、kind、状态和过期时间；
- 新记忆默认 pending；
- 用户批准后才能被 Agent 检索；
- 支持更新、删除和 TTL；
- namespace 推荐使用 `user:<id>`。

## 实验

保存“偏好简洁风格”，在批准前后分别搜索；创建立即过期记忆。

## 验收

待审批、拒绝和过期记忆不会进入模型上下文。
