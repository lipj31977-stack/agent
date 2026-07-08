# 本地 RAG 资料库（Qwen + Streamlit）

这是一个适合作为“写作 Agent 项目资料底座”的本地 RAG MVP。

它支持：

- 从前端上传本地资料；
- 支持 `.md`、`.txt`、文本型 `.pdf`、`.docx`；
- 上传后保存原文件；
- 用 SQLite 显示已上传资料、状态、片段数；
- 用 Qwen embedding 写入 Chroma 本地向量库；
- 前端输入问题后检索资料片段；
- 用 Qwen 最新模型基于检索片段生成回答；
- 展示引用来源和原文片段；
- Markdown 按标题分节，DOCX 识别标题样式，PDF 保留页码；
- 支持单个资料或全部资料重建索引；
- 支持按 Chroma cosine distance 阈值过滤弱相关结果。

## Streamlit 是否稳定

对这个项目的第一版来说，Streamlit 是可行且稳定的。它非常适合文件上传、表格展示、按钮触发、文本输入、结果展示这类数据应用。

但它不适合一开始就做复杂多人协作、精细权限、复杂前端状态管理或高并发部署。等 RAG 链路稳定后，如果要做正式产品，再迁移到 React / Next.js + FastAPI 会更合适。

## 技术栈

- Python 3.11
- Streamlit
- OpenAI Python SDK，调用阿里云百炼 OpenAI-compatible API
- Qwen chat model：默认 `qwen3.7-max`
- Qwen embedding model：默认 `text-embedding-v4`
- Chroma 本地向量库
- SQLite 文件元数据
- pypdf / python-docx 文档解析

> 说明：`qwen3.7-max` 是按阿里云百炼当前模型列表设置的默认模型。如果你的账号暂未开通，可在 `.env` 里改成 `qwen3.7-plus`、`qwen-plus-latest` 或你账号可用的 Qwen 模型。

## 项目结构

```text
local-rag-qwen/
├── app.py
├── environment.yml
├── requirements.txt
├── .env.example
├── sample_docs/
│   └── multi_agent_writing_notes.md
├── data/
│   ├── uploads/
│   ├── chroma/
│   └── metadata.sqlite
└── src/
    ├── config.py
    ├── file_utils.py
    ├── metadata_db.py
    ├── loaders.py
    ├── chunking.py
    ├── qwen_client.py
    ├── vector_store.py
    ├── rag_service.py
    └── writing_agents/
        ├── definitions.py
        ├── schemas.py
        └── workflow.py
```

写作 Agent 的第一版定义见：

- `docs/writing_agents.md`
- `src/writing_agents/definitions.py`
- `src/writing_agents/schemas.py`
- `src/writing_agents/workflow.py`

## 安装

进入项目目录：

```powershell
cd E:\WeGameApps\AInative\local-rag-qwen
```

创建 conda 环境：

```powershell
conda env create -f environment.yml
conda activate local-rag-qwen
```

如果环境已经存在：

```powershell
conda activate local-rag-qwen
pip install -r requirements.txt
```

## 配置 Qwen

复制环境变量模板：

```powershell
Copy-Item .env.example .env
```

编辑 `.env`：

```env
QWEN_API_KEY=你的阿里云百炼APIKey
QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
QWEN_MODEL=qwen3.7-max
QWEN_EMBEDDING_MODEL=text-embedding-v4
RAG_CHUNK_SIZE=900
RAG_CHUNK_OVERLAP=150
RAG_TOP_K=5
RAG_MAX_DISTANCE=0.75
```

也可以使用：

```env
DASHSCOPE_API_KEY=你的阿里云百炼APIKey
```

## 运行

```powershell
streamlit run app.py
```

默认访问：

```text
http://localhost:8501
```

## 推荐测试流程

1. 打开页面；
2. 上传 `sample_docs/multi_agent_writing_notes.md`；
3. 等待入库成功；
4. 切换到“检索问答”；
5. 提问：

```text
为什么写作多 agent 项目应该先做本地 RAG？
```

系统会返回回答，并展示引用片段。

## 查看写作 Agent 工作情况

页面中有“写作 Agent”标签页，可以查看：

- 6 个写作 agent 的定义、职责、工具和失败模式；
- 当前 agent 状态，例如“已定义”“RAG 可用，待执行”“待上游结果”；
- 输入文章主题、受众、风格、人物后生成本次文章的工作流蓝图；
- 每一步由哪个 agent 负责、需要什么输入、预期输出什么结果。

当前这个页面只展示 agent 工作流蓝图，还不会真正调用 Qwen 执行写作任务。下一阶段可以先接入总编辑 Agent，让它自动生成 `WritingPlan`。

## 重建索引

以下情况建议重建索引：

- 修改了 `RAG_CHUNK_SIZE` 或 `RAG_CHUNK_OVERLAP`；
- 修改了 embedding 模型；
- 修改了文档解析或切分逻辑；
- 资料入库失败后想重新处理。

在“资料”页面可以：

- 选择某个资料，点击“重建所选索引”；
- 点击“重建全部资料索引”。

重建索引会重新调用 embedding API，因此会消耗对应模型额度。

## 相关性阈值

检索问答页有“最大距离阈值”滑块。Chroma cosine distance 越小，表示越相关。

经验上：

- `0.50` 左右更严格，适合避免乱答；
- `0.75` 是当前默认值；
- `1.00` 以上更宽松，适合资料较少或问题表述不精确时使用。

## 第一版限制

- 扫描件 PDF 暂不支持 OCR；
- 上传文件大小限制为 50 MB；
- Qwen API Key 缺失时，页面可打开，但入库和问答无法完成；
- 当前是单机本地版本，没有用户权限和多用户隔离；
- 删除资料会同时删除 SQLite 记录、本地原文件和 Chroma 向量。

## 后续改进建议

1. 增加 OCR，支持扫描 PDF 和图片；
2. 增加标签、资料分组、项目空间；
3. 增加混合检索：向量检索 + 关键词检索 + 重排序；
4. 把总编辑 Agent 接入 Qwen，自动生成 `WritingPlan`；
5. 把调研 Agent 接入现有 RAG，自动生成 `ResearchBrief`；
6. 用 FastAPI 把 RAG 能力封装成接口，供多 Agent 工作流调用。
