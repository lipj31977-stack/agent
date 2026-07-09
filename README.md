# 本地 RAG 资料库（Qwen + Streamlit）

这是一个基于本地 RAG 的人物写作 Agent 应用。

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
- 一键执行人物写作的规划、调研、人物档案、初稿、审核和修订；
- 为正文生成可校验的 `[S1]` 来源编号和文末来源表；
- 使用 SQLite 持久化写作项目和每个 Agent 的输出；
- 支持查看历史项目、从失败步骤重试和下载最终 Markdown。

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
│   ├── multi_agent_writing_notes.md
│   └── fictional_character_profile.md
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
        ├── workflow.py
        ├── runtime.py
        └── project_db.py
```

人物写作 Agent 的定义与运行器见：

- `docs/writing_agents.md`
- `src/writing_agents/definitions.py`
- `src/writing_agents/schemas.py`
- `src/writing_agents/workflow.py`
- `src/writing_agents/runtime.py`
- `src/writing_agents/project_db.py`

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

## 执行人物写作

页面中的“写作 Agent”标签页提供完整人物写作流程：

1. 输入人物文章主题、受众、风格和目标字数；
2. 可手动填写主要人物，也可以让总编辑从主题和资料推断；
3. 选择资料范围，留空表示检索全部已入库资料；
4. 点击“开始一键写作”；
5. 查看规划、调研、人物档案、初稿、审核和修订记录；
6. 在项目历史中重新打开或下载最终 Markdown。

具体事实只允许来自本地资料。资料不足时系统会保留文章，但会明确显示资料缺口；
未知来源编号不会进入文末来源表，项目会标记为“已完成（有警告）”。

项目执行过程中每一步都会写入 SQLite。任务失败或程序中断后，可以从失败步骤重试，
已经完成的上游步骤会直接复用。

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

## 运行测试

```powershell
conda activate local-rag-qwen
pytest -q
```

自动化测试使用 mock 模型和临时 SQLite，不会消耗 Qwen API 额度。

## 后续改进建议

1. 增加 OCR，支持扫描 PDF 和图片；
2. 增加标签、资料分组、项目空间；
3. 增加混合检索：向量检索 + 关键词检索 + 重排序；
4. 增加人工编辑中间产物后继续执行；
5. 增加后台任务队列和取消任务能力；
6. 用 FastAPI 封装工作流，支持正式前端和多用户隔离。
