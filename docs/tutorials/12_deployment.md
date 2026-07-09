# 第12章：容器化与生产边界

## 原理

本地 SQLite 适合实践和单机演示；正式多用户部署应将状态、队列和文件存储拆分。

## 实现

- Dockerfile 使用项目 Conda 环境；
- Compose 提供 API、Streamlit、PostgreSQL 和 Redis；
- 数据目录使用 volume；
- API 提供健康检查；
- `.env.production.example` 列出生产配置。

## 运行

```powershell
Copy-Item .env.production.example .env
docker compose up --build
```

## 验收

API `/health` 正常；容器重启后数据卷仍存在。

> 当前代码的数据访问层仍以 SQLite 为默认实现。PostgreSQL/Redis 是迁移边界和部署基础设施，正式公网部署前必须实现对应存储适配器、认证和密钥管理。
