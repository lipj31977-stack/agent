# 多 Agent 真实人物写作案例与测评

## 目标

这组案例用于比较 `custom`、`single_agent` 和 `langgraph` 三种编排模式。资料抓取与模型实验分离，所有模式使用同一份来源快照。

首批案例：

| 案例 ID | 主题 | 核心能力 |
|---|---|---|
| `nasa_hidden_figures` | NASA 女性计算团队 | 三人物并行、人物隔离、时间线 |
| `tu_youyou_artemisinin` | 屠呦呦与 523 项目 | 个人与团队贡献边界、引用覆盖 |
| `telephone_invention_dispute` | 电话发明归属 | 来源冲突、证据仲裁、争议保留 |
| `feifei_li_research_evolution` | 李飞飞研究方向演进 | 跨时期轨迹、时效信息、访问日期 |

## 资料构建

在 Conda 环境中执行：

```powershell
conda activate local-rag-qwen
python scripts/build_real_case_dataset.py
```

只更新单个案例：

```powershell
python scripts/build_real_case_dataset.py --case nasa_hidden_figures
```

每个案例生成：

```text
sample_docs/real_cases/<case_id>/
├── case.json
├── source_manifest.json
├── source_01.md
├── ...
└── expected_claims.json
```

脚本不会保存网页全文、图片或完整 PDF。Markdown 只包含短摘录、中文摘要、可验证事实、争议边界、URL、访问时间和内容哈希。来源发生变化时，旧文件进入 `history/<timestamp>/`。远端抓取失败时使用人工整理内容降级，并在清单中写入 `curated_fallback`，不能冒充成功抓取。

## 分阶段实验

1. 先构建资料并在 Streamlit“评测”页执行“案例资料入库”。
2. 运行 `custom`。检查确定性指标、成本和文章后再继续。
3. 只有 `custom` 完成且通过确定性指标后，才允许运行 `single_agent`。
4. `single_agent` 完成后才允许运行 `langgraph`。
5. 模型辅助评分需要单独点击“运行独立 LLM Judge”。
6. 人工评分使用盲评编号，不在评分表单中暴露编排器名称。

基准实验建议关闭人工审批，以保证模式间输入一致。演示 human-in-the-loop 时可开启审批；项目会在计划和人物档案节点持久化暂停。

## 指标边界

确定性指标包括：

- 引用有效率：正文编号都能在来源表中找到，目标 100%。
- 引用数量与核心事实覆盖率：核心事实在同一段落中出现有效引用，覆盖目标至少 90%。
- 人物隔离率：禁止的事实误归属为 0。
- 并行完整率：人物档案分支达到预期数量。
- 冲突发现率：预设争议均被明确呈现。
- 克制率：资料无法支持的结论必须标记缺口。
- 字数偏差：目标字数 ±20%。
- 时效信息：案例 4 必须保留访问日期。

`LLM Judge` 只评估事实支持、时间线、动机推测、事实/观点/争议区分和返工路由。它单独展示，不能覆盖或混入确定性指标。

人工评分采用 1～5 分：

- 事实可靠性
- 人物一致性
- 结构和可读性
- 来源透明度
- 对争议和不确定性的处理

## 可重复性记录

每次真实运行保存在 SQLite 的 `real_case_runs` 表，记录：

- 模型与 embedding 模型；
- RAG 分块、召回数和距离阈值；
- 来源 URL、访问时间与 SHA-256；
- Prompt/运行代码 SHA-256；
- 编排器、项目 ID、状态和确定性结果；
- 调用次数、耗时、审批/返工次数和终稿快照；
- 独立的 LLM Judge 结果。

人工评分保存在 `real_case_human_reviews` 表。原始写作项目仍保存在 `writing_projects` 和 `writing_steps`，因此应用重启后可继续查看。

## 运行检查

```powershell
conda activate local-rag-qwen
python -m compileall src scripts
pytest -q
streamlit run app.py
```

同一轮模式对照必须冻结模型、温度策略、RAG 参数和资料快照。优先比较质量—调用次数—耗时的 Pareto 关系，不使用一个混合总分掩盖失败项。
