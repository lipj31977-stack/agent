# 第11章：事件流与后台任务

## 原理

长任务不能绑定浏览器请求。后台执行器负责生命周期，UI 只提交命令和订阅事件。

## 实现

- `BackgroundTaskManager` 使用幂等键；
- `WorkflowEventStore` 持久化事件并支持订阅；
- FastAPI 提供创建、启动、审批、取消和 SSE；
- Streamlit 继续作为本地控制台。

## 运行

```powershell
uvicorn src.api:app --reload
```

## 验收

相同幂等键不会创建重复任务；事件重连后可先读取历史再接收实时数据。
