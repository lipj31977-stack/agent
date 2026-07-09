# 第6章：来源冲突与仲裁

## 原理

相同 subject/predicate 出现不同 value 时形成冲突集。仲裁只能依据证据强度，不能让模型凭感觉选择。

## 实现

- `Claim` 表示结构化断言；
- `Evidence` 保存来源类型和可靠度；
- `detect_conflicts()` 聚合同一事实槽；
- `arbitrate_conflict()` 选择证据更强结论或保留争议。

## 实验

给“加入年份”提供两个冲突来源，分别设置相同和不同可靠度。

## 验收

证据相同时必须显示争议；被舍弃说法仍保留在 ConflictSet。
