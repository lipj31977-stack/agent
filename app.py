from __future__ import annotations

import json

import streamlit as st

from src import metadata_db
from src.config import get_settings
from src.rag_service import (
    answer_question,
    delete_document,
    ingest_payload,
    reindex_all_documents,
    reindex_document,
)
from src.vector_store import vector_count
from src.writing_agents import (
    ApprovalDecision,
    ArticleRequest,
    create_writing_project,
    delete_writing_project,
    get_writing_project,
    get_agent_definition,
    list_writing_projects,
    retry_writing_project,
)
from src.writing_agents.evaluation import (
    load_real_evaluation_cases,
    list_evaluation_cases,
    portfolio_metrics,
    run_contract_evaluation,
)
from src.writing_agents.orchestrators import get_orchestrator
from src.writing_agents.project_db import (
    create_real_case_human_review,
    list_evaluation_runs,
    list_real_case_human_reviews,
    list_real_case_runs,
)
from src.writing_agents.real_case_evaluation import (
    blind_label,
    comparison_rows,
    list_built_real_cases,
)
from src.writing_agents.real_case_runner import (
    create_real_case_run,
    evaluate_existing_real_case_run,
    ingest_real_case,
    run_real_case,
    stage_gate,
)
from src.writing_agents.real_cases import REAL_CASES


st.set_page_config(page_title="本地 RAG 资料库", layout="wide")


def _status_label(status: str) -> str:
    return {
        "indexed": "已入库",
        "processing": "处理中",
        "failed": "失败",
        "duplicate": "重复",
    }.get(status, status)


def _format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.1f} MB"


def _document_options(documents: list[dict]) -> dict[str, str]:
    return {
        document["doc_id"]: f"{document['original_name']}（{document['chunk_count']} 个片段）"
        for document in documents
        if document["status"] == "indexed"
    }


def render_sidebar() -> None:
    settings = get_settings()
    with st.sidebar:
        st.subheader("系统状态")
        st.caption("当前模型")
        st.code(settings.model_label, language="text")

        if settings.has_api_key:
            st.success("已检测到 Qwen API Key")
        else:
            st.warning("未检测到 Qwen API Key，上传入库和问答会失败。")

        try:
            st.metric("向量片段数", vector_count())
        except Exception as exc:
            st.caption(f"向量库暂不可用：{exc}")

        st.caption("支持格式：.md / .txt / .pdf / .docx")


def render_upload_tab() -> None:
    st.subheader("上传资料")
    uploaded_files = st.file_uploader(
        "选择本地资料",
        type=["md", "txt", "pdf", "docx"],
        accept_multiple_files=True,
    )

    col_upload, col_hint = st.columns([1, 2])
    with col_upload:
        submit = st.button("上传并入库", type="primary", width="stretch")
    with col_hint:
        st.caption("重复文件会根据 SHA-256 自动跳过。文本型 PDF 可直接解析，扫描件 PDF 第一版暂不支持 OCR。")

    if submit:
        if not uploaded_files:
            st.info("请先选择文件。")
            return
        for uploaded_file in uploaded_files:
            with st.spinner(f"正在处理 {uploaded_file.name} ..."):
                try:
                    result = ingest_payload(uploaded_file.name, uploaded_file.getvalue())
                    if result.status == "duplicate":
                        st.info(f"{result.file_name}: {result.message}")
                    else:
                        st.success(
                            f"{result.file_name}: {result.message}共 {result.chunk_count} 个片段。"
                        )
                except Exception as exc:
                    st.error(f"{uploaded_file.name}: 入库失败，{exc}")


def render_documents_tab() -> None:
    st.subheader("已上传资料")
    documents = metadata_db.list_documents()
    if not documents:
        st.info("还没有上传资料。")
        return

    table_rows = [
        {
            "文件名": document["original_name"],
            "格式": document["file_type"],
            "大小": _format_size(document["file_size"]),
            "状态": _status_label(document["status"]),
            "片段数": document["chunk_count"],
            "上传时间": document["uploaded_at"],
            "错误信息": document["error_message"],
        }
        for document in documents
    ]
    st.dataframe(table_rows, hide_index=True, width="stretch")

    indexed_options = _document_options(documents)
    all_options = {
        document["doc_id"]: f"{document['original_name']}（{_status_label(document['status'])}）"
        for document in documents
    }

    st.divider()
    st.subheader("资料管理")
    selected_delete = st.selectbox(
        "选择要管理的资料",
        options=list(all_options.keys()),
        format_func=lambda doc_id: all_options[doc_id],
        index=None,
        placeholder="选择一个文件",
    )

    col_reindex_one, col_delete = st.columns([1, 1])
    if col_reindex_one.button("重建所选索引", disabled=selected_delete is None):
        if not selected_delete:
            st.info("请先选择资料。")
        else:
            with st.spinner("正在重新解析、切分并生成向量..."):
                try:
                    result = reindex_document(selected_delete)
                    st.success(f"{result.file_name}: {result.message}共 {result.chunk_count} 个片段。")
                except Exception as exc:
                    st.error(f"重建失败：{exc}")

    if col_delete.button("删除资料和向量", disabled=selected_delete is None):
        if selected_delete and delete_document(selected_delete):
            st.success("已删除。")
            st.rerun()
        else:
            st.error("删除失败，未找到该资料。")

    if st.button("重建全部资料索引", disabled=not documents, width="stretch"):
        with st.spinner("正在重建全部资料索引，这会重新调用 embedding API..."):
            summary = reindex_all_documents()
            if summary.failed:
                st.warning(f"完成：成功 {summary.succeeded}，失败 {summary.failed}。")
            else:
                st.success(f"完成：成功重建 {summary.succeeded} 个资料。")
            with st.expander("查看重建日志"):
                for message in summary.messages:
                    st.write(message)

    if indexed_options:
        st.caption("已入库资料可以在“检索问答”中选择检索范围。")


def render_search_tab() -> None:
    st.subheader("检索问答")
    documents = metadata_db.list_documents()
    options = _document_options(documents)

    if not options:
        st.info("请先上传并成功入库至少一个资料文件。")
        return

    selected_docs = st.multiselect(
        "检索范围",
        options=list(options.keys()),
        format_func=lambda doc_id: options[doc_id],
        placeholder="默认检索所有已入库资料",
    )

    settings = get_settings()
    top_k = st.slider("返回片段数", min_value=1, max_value=10, value=settings.top_k)
    max_distance = st.slider(
        "最大距离阈值",
        min_value=0.10,
        max_value=1.50,
        value=float(settings.max_distance),
        step=0.05,
        help="Chroma cosine distance 越小越相关。阈值越低越严格，越高越宽松。",
    )
    question = st.text_area(
        "输入问题",
        height=120,
        placeholder="例如：这份资料里对多 agent 写作系统有什么建议？",
    )

    col_answer, col_retrieve = st.columns([1, 1])
    run_answer = col_answer.button("生成回答", type="primary", width="stretch")
    run_retrieve = col_retrieve.button("只检索片段", width="stretch")

    if run_answer or run_retrieve:
        try:
            selected = selected_docs or None
            if run_retrieve:
                from src.rag_service import retrieve_context

                contexts = retrieve_context(
                    question,
                    top_k=top_k,
                    max_distance=max_distance,
                    selected_doc_ids=selected,
                )
                answer = ""
            else:
                answer, contexts = answer_question(
                    question,
                    top_k=top_k,
                    max_distance=max_distance,
                    selected_doc_ids=selected,
                )
        except Exception as exc:
            st.error(str(exc))
            return

        if answer:
            st.markdown("### 回答")
            st.markdown(answer)

        st.markdown("### 来源片段")
        if not contexts:
            st.info("没有检索到相关片段。")
        for index, context in enumerate(contexts, start=1):
            metadata = context["metadata"]
            title = (
                f"[{index}] {context['source']} "
                f"| distance={context['distance']:.4f} "
                f"| relevance={context.get('relevance', 0):.2f}"
            )
            with st.expander(title, expanded=index == 1):
                heading = metadata.get("heading")
                if heading:
                    st.caption(f"标题/章节：{heading}")
                st.write(context["text"])
                st.caption(f"doc_id: {metadata.get('doc_id', '')}")


def _parse_character_names(raw_text: str) -> list[str]:
    separators = [",", "，", "、", "\n", ";", "；"]
    normalized = raw_text
    for separator in separators:
        normalized = normalized.replace(separator, ",")
    return [item.strip() for item in normalized.split(",") if item.strip()]


def _writing_status_label(status: str) -> str:
    return {
        "pending": "待执行",
        "running": "执行中/已中断",
        "completed": "已完成",
        "completed_with_warnings": "已完成（有警告）",
        "waiting_plan_approval": "等待写作计划审批",
        "waiting_profile_approval": "等待人物档案审批",
        "waiting_manual_intervention": "等待人工处理",
        "failed": "失败",
    }.get(status, status)


def _run_project_with_status(project_id: str, *, retry: bool = False) -> None:
    with st.status("正在执行人物写作工作流…", expanded=True) as status_box:
        def on_progress(step_id: str, status: str, message: str) -> None:
            icon = {
                "running": "⏳",
                "completed": "✅",
                "reused": "♻️",
                "failed": "❌",
                "completed_with_warnings": "⚠️",
            }.get(status, "•")
            status_box.write(f"{icon} `{step_id}`：{message}")

        try:
            if retry:
                result = retry_writing_project(
                    project_id,
                    progress_callback=on_progress,
                )
            else:
                project = get_writing_project(project_id)
                if project is None:
                    raise ValueError("写作项目不存在。")
                result = get_orchestrator(project["orchestrator"]).start(
                    project_id,
                    progress_callback=on_progress,
                )
        except Exception as exc:
            status_box.update(label="写作任务失败", state="error", expanded=True)
            st.error(f"执行失败：{exc}")
            return

        status_box.update(
            label=f"写作任务完成：{_writing_status_label(result.status)}",
            state="complete",
            expanded=result.status != "completed",
        )
        st.session_state["selected_writing_project"] = project_id
        if result.status.startswith("waiting_"):
            st.info("流程已安全暂停，请在项目详情中完成审批。")
        elif result.status == "completed":
            st.success("人物文章已经完成并保存。")
        else:
            st.warning("人物文章已经生成，但存在资料或引用警告。")


def _render_approval(project: dict) -> None:
    pending = project.get("pending_approval")
    if not pending:
        return
    checkpoint_labels = {
        "plan": "写作计划",
        "profiles": "人物档案",
        "manual_intervention": "人工处理",
    }
    checkpoint = pending["checkpoint"]
    st.markdown(f"### 审批：{checkpoint_labels.get(checkpoint, checkpoint)}")
    st.caption("批准后继续；编辑会替换当前结构化结果；驳回会重新执行相关步骤。")
    with st.form(f"approval_form_{pending['approval_id']}"):
        action_label = st.radio(
            "审批决定",
            ["批准", "编辑后批准", "驳回重做"],
            horizontal=True,
        )
        edited_json = st.text_area(
            "结构化结果（JSON）",
            value=json.dumps(
                pending["payload"],
                ensure_ascii=False,
                indent=2,
            ),
            height=360,
            disabled=action_label != "编辑后批准",
        )
        user_evidence_raw = st.text_area(
            "人工补充证据（可选，每行一条）",
            placeholder="这些内容会保存为 [U1]、[U2]，不会冒充本地资料。",
        )
        feedback = st.text_area(
            "审批意见",
            placeholder="驳回时请说明需要重新处理的问题。",
        )
        submitted = st.form_submit_button(
            "提交审批并继续",
            type="primary",
            width="stretch",
        )
    if not submitted:
        return
    try:
        action_map = {
            "批准": "approve",
            "编辑后批准": "edit",
            "驳回重做": "reject",
        }
        patches = json.loads(edited_json) if action_label == "编辑后批准" else {}
        evidence = [
            line.strip()
            for line in user_evidence_raw.splitlines()
            if line.strip()
        ]
        decision = ApprovalDecision(
            action=action_map[action_label],
            checkpoint=checkpoint,
            patches=patches,
            user_evidence=evidence,
            feedback=feedback,
        )
        orchestrator = get_orchestrator(project["orchestrator"])
        with st.status("正在恢复工作流…", expanded=True):
            orchestrator.resume(project["project_id"], decision)
        st.success("审批已保存，工作流已继续。")
        st.rerun()
    except Exception as exc:
        st.error(f"审批失败：{exc}")


def _render_writing_project_detail(project_id: str) -> None:
    project = get_writing_project(project_id)
    if project is None:
        st.warning("项目不存在或已被删除。")
        return

    col_status, col_updated, col_actions = st.columns([1, 1, 2])
    col_status.metric("项目状态", _writing_status_label(project["status"]))
    col_updated.metric("更新时间", project["updated_at"])
    with col_actions:
        retry_disabled = project["status"] not in {"pending", "running", "failed"}
        retry_clicked = st.button(
            "从失败步骤重试",
            disabled=retry_disabled,
            width="stretch",
            key=f"retry_{project_id}",
        )
        delete_clicked = st.button(
            "删除写作项目",
            width="stretch",
            key=f"delete_{project_id}",
        )

    if retry_clicked:
        _run_project_with_status(project_id, retry=True)
        st.rerun()
    if delete_clicked:
        if delete_writing_project(project_id):
            st.session_state.pop("selected_writing_project", None)
            st.success("写作项目已删除，原始资料未受影响。")
            st.rerun()

    if project["error_message"]:
        st.error(
            f"失败步骤：{project['current_step'] or '未知'}；"
            f"错误：{project['error_message']}"
        )
    for warning in project["warnings"]:
        st.warning(warning)
    _render_approval(project)

    metrics = project.get("metrics", {})
    metric_cols = st.columns(4)
    metric_cols[0].metric("模型调用", metrics.get("model_calls", 0))
    metric_cols[1].metric(
        "累计耗时",
        f"{metrics.get('duration_ms', 0) / 1000:.1f}s",
    )
    metric_cols[2].metric(
        "人工干预",
        metrics.get("human_interventions", 0),
    )
    metric_cols[3].metric("返工轮数", project.get("rework_count", 0))

    if project["steps"]:
        st.markdown("#### Agent 执行记录")
        step_rows = [
            {
                "步骤": step["step_id"],
                "Agent": get_agent_definition(step["agent_id"]).name,
                "状态": _writing_status_label(step["status"]),
                "尝试次数": step["attempt_count"],
                "模型调用": step.get("model_calls", 0),
                "耗时(ms)": step.get("duration_ms", 0),
                "错误": step["error_message"],
            }
            for step in project["steps"]
        ]
        st.dataframe(step_rows, hide_index=True, width="stretch")
        for step in project["steps"]:
            agent = get_agent_definition(step["agent_id"])
            label = (
                f"{agent.name} · {step['step_id']} · "
                f"{_writing_status_label(step['status'])}"
            )
            with st.expander(label):
                if step["result_markdown"]:
                    st.markdown(step["result_markdown"])
                    branch_results = step.get("output", {}).get(
                        "branch_results",
                        [],
                    )
                    if branch_results:
                        st.markdown("**并行分支**")
                        st.dataframe(
                            [
                                {
                                    "任务": item["task_id"],
                                    "Agent": item["agent_id"],
                                    "状态": item["status"],
                                    "耗时(ms)": item["duration_ms"],
                                    "错误": item["error_message"],
                                }
                                for item in branch_results
                            ],
                            hide_index=True,
                            width="stretch",
                        )
                    if step.get("route_reason"):
                        st.caption(f"返工原因：{step['route_reason']}")
                    if step.get("diff_text"):
                        st.code(step["diff_text"], language="diff")
                elif step["error_message"]:
                    st.error(step["error_message"])
                else:
                    st.caption("该步骤尚未产生输出。")

    if project.get("route_events"):
        st.markdown("#### 返工路由")
        st.dataframe(
            [
                {
                    "轮次": item["rework_round"],
                    "问题类型": item["category"],
                    "目标 Agent": item["route_to"],
                    "原因": item["reason"],
                }
                for item in project["route_events"]
            ],
            hide_index=True,
            width="stretch",
        )
    if project.get("user_evidence"):
        st.markdown("#### 人工补充证据")
        st.dataframe(project["user_evidence"], hide_index=True, width="stretch")

    if project["final_markdown"]:
        st.markdown("### 最终人物文章")
        st.markdown(project["final_markdown"])
        safe_name = "".join(
            char if char.isalnum() or char in "-_" else "_"
            for char in project["topic"]
        ).strip("_") or "character_article"
        st.download_button(
            "下载 Markdown",
            data=project["final_markdown"].encode("utf-8"),
            file_name=f"{safe_name}.md",
            mime="text/markdown",
            type="primary",
            width="stretch",
            key=f"download_{project_id}",
        )


def render_agents_tab() -> None:
    st.subheader("人物写作 Agent 工作台")
    st.caption("一键完成规划、调研、人物档案、初稿、审核和修订；所有步骤自动保存。")
    settings = get_settings()
    documents = metadata_db.list_documents()
    indexed_options = _document_options(documents)
    active_agent_ids = [
        "chief_editor",
        "researcher",
        "character_curator",
        "writer",
        "reviewer",
    ]
    col_agents, col_docs, col_projects = st.columns([1, 1, 1])
    col_agents.metric("参与 Agent", len(active_agent_ids))
    col_docs.metric("可用资料", len(indexed_options))
    col_projects.metric("写作项目", len(list_writing_projects()))

    st.divider()
    st.markdown("### 新建人物文章")
    with st.form("character_writing_form"):
        topic = st.text_input(
            "人物文章主题",
            placeholder="例如：林舟如何从基层工程师成长为社区技术带头人",
        )
        col_type, col_audience = st.columns([1, 1])
        article_type = col_type.selectbox(
            "文章类型",
            ["人物故事", "人物传记", "人物分析"],
            index=0,
        )
        audience = col_audience.text_input("目标读者", value="普通读者")
        style = st.text_input("写作风格", value="清晰、直接、有依据")
        word_count = st.number_input("目标字数", min_value=500, max_value=10000, value=2000, step=500)
        characters_raw = st.text_input(
            "主要人物（可选）",
            placeholder="留空时由总编辑从主题和资料推断；多人用逗号分隔",
        )
        selected_docs = st.multiselect(
            "资料范围",
            options=list(indexed_options.keys()),
            format_func=lambda doc_id: indexed_options[doc_id],
            placeholder="默认检索全部已入库资料",
        )
        notes = st.text_area(
            "补充要求",
            height=90,
            placeholder="例如：重点写关键转折，资料没有说明的动机不要推测。",
        )
        orchestrator_label = st.selectbox(
            "编排模式",
            [
                "自研多 Agent",
                "LangGraph 多 Agent",
                "单 Agent 基线",
            ],
            help="三种模式共享资料、项目记录和评测指标。",
        )
        disabled_reason = ""
        if not settings.has_api_key:
            disabled_reason = "缺少 Qwen API Key"
        elif not indexed_options:
            disabled_reason = "请先上传并入库人物资料"
        submitted = st.form_submit_button(
            "开始一键写作",
            type="primary",
            width="stretch",
            disabled=bool(disabled_reason),
        )
        if disabled_reason:
            st.caption(f"当前不可执行：{disabled_reason}。")

    if submitted:
        try:
            request = ArticleRequest(
                topic=topic,
                article_type=article_type,
                audience=audience,
                style=style,
                word_count=int(word_count),
                major_characters=_parse_character_names(characters_raw),
                selected_doc_ids=selected_docs,
                notes=notes,
            )
            orchestrator_map = {
                "自研多 Agent": "custom",
                "LangGraph 多 Agent": "langgraph",
                "单 Agent 基线": "single_agent",
            }
            orchestrator_name = orchestrator_map[orchestrator_label]
            project_id = create_writing_project(
                request,
                approval_mode=orchestrator_name != "single_agent",
                orchestrator=orchestrator_name,
            )
            st.session_state["selected_writing_project"] = project_id
            _run_project_with_status(project_id)
        except Exception as exc:
            st.error(f"无法创建写作任务：{exc}")

    st.divider()
    st.markdown("### 项目历史")
    projects = list_writing_projects()
    if not projects:
        st.info("还没有人物写作项目。")
        return
    project_options = {
        item["project_id"]: (
            f"{item['topic']} · {_writing_status_label(item['status'])} · "
            f"{item['updated_at']}"
        )
        for item in projects
    }
    selected_from_state = st.session_state.get("selected_writing_project")
    option_ids = list(project_options)
    default_index = (
        option_ids.index(selected_from_state)
        if selected_from_state in project_options
        else 0
    )
    selected_project = st.selectbox(
        "选择项目",
        options=option_ids,
        format_func=lambda item: project_options[item],
        index=default_index,
    )
    st.session_state["selected_writing_project"] = selected_project
    _render_writing_project_detail(selected_project)


def _real_metric_rows(result: dict) -> list[dict]:
    rows = []
    for name, payload in result.get("metrics", {}).items():
        value = payload.get("value")
        if value is None:
            value = payload.get("actual", payload.get("detected", ""))
        rows.append(
            {
                "指标": name,
                "结果": value,
                "是否通过": "是" if payload.get("passed") else "否",
            }
        )
    return rows


def _render_real_case_evaluation() -> None:
    st.markdown("### 真实人物写作案例")
    st.caption(
        "资料文件仅包含必要短摘录、中文摘要、URL、访问时间和哈希；"
        "默认按 custom → single_agent → LangGraph 分阶段运行。"
    )
    case_map = {item["case_id"]: item for item in REAL_CASES}
    selected_case = st.selectbox(
        "案例",
        options=list(case_map),
        format_func=lambda case_id: case_map[case_id]["title"],
        key="real_case_id",
    )
    case = case_map[selected_case]
    st.write(case["topic"])

    build_col, ingest_col = st.columns(2)
    with build_col:
        if st.button("构建/更新当前案例资料", width="stretch"):
            from scripts.build_real_case_dataset import build_case

            with st.spinner("检查远端来源并生成安全快照……"):
                result = build_case(case)
            if result["fetch_warnings"]:
                st.warning(f"完成，但有 {len(result['fetch_warnings'])} 个抓取警告。")
            else:
                st.success("资料快照已构建。")
            st.rerun()
    with ingest_col:
        if st.button("将当前案例资料入库", width="stretch"):
            with st.spinner("生成向量并入库……"):
                results = ingest_real_case(selected_case)
            st.success(f"已处理 {len(results)} 份案例资料。")

    built = list_built_real_cases()
    if built:
        st.dataframe(
            [item for item in built if item["case_id"] == selected_case],
            hide_index=True,
            width="stretch",
        )
    else:
        st.info("尚未构建真实案例资料。")

    approval_mode = st.checkbox(
        "启用人工审批点",
        value=False,
        help="基准实验建议关闭以保证可重复；演示审批能力时开启。",
    )
    st.markdown("#### 分阶段运行")
    columns = st.columns(3)
    mode_labels = {
        "custom": "1. Custom",
        "single_agent": "2. Single Agent",
        "langgraph": "3. LangGraph",
    }
    for column, (mode, label) in zip(columns, mode_labels.items()):
        allowed, reason = stage_gate(selected_case, mode)
        with column:
            if st.button(
                label,
                disabled=not allowed,
                help=reason or "创建并运行该阶段",
                width="stretch",
                key=f"run_real_{selected_case}_{mode}",
            ):
                with st.spinner(f"正在运行 {label}……"):
                    run_id = create_real_case_run(
                        selected_case,
                        mode,
                        approval_mode=approval_mode,
                    )
                    state = run_real_case(run_id)
                if state.status.startswith("waiting_"):
                    st.warning(
                        f"项目已暂停在 {state.approval_checkpoint} 审批点。"
                        "请在“写作 Agent”页审批后回到此处重新评测。"
                    )
                else:
                    st.success(f"运行结束：{state.status}")
                st.rerun()

    runs = list_real_case_runs(case_id=selected_case)
    if not runs:
        return
    st.markdown("#### 运行记录")
    blind_review_mode = st.checkbox(
        "盲评视图（隐藏编排器）",
        value=True,
        key=f"blind_view_{selected_case}",
    )
    st.dataframe(
        [
            ({
                "盲评编号": blind_label(item["run_id"]),
                "状态": item["status"],
                "确定性通过": item.get("deterministic", {}).get("passed"),
                "模型": item.get("config", {}).get("model", ""),
                "创建时间": item["created_at"],
            } if blind_review_mode else {
                "盲评编号": blind_label(item["run_id"]),
                "编排器": item["orchestrator"],
                "状态": item["status"],
                "确定性通过": item.get("deterministic", {}).get("passed"),
                "模型": item.get("config", {}).get("model", ""),
                "创建时间": item["created_at"],
            })
            for item in runs
        ],
        hide_index=True,
        width="stretch",
    )
    run_map = {item["run_id"]: item for item in runs}
    selected_run_id = st.selectbox(
        "查看运行",
        options=list(run_map),
        format_func=blind_label,
        key=f"real_case_run_{selected_case}",
    )
    selected_run = run_map[selected_run_id]
    completed = selected_run["status"] in {
        "completed",
        "completed_with_warnings",
    }
    if selected_run.get("project_id") and st.button(
        "在写作 Agent 页打开关联项目",
        width="stretch",
    ):
        st.session_state["selected_writing_project"] = selected_run["project_id"]
        st.info("已选中关联项目，请切换到“写作 Agent”页查看或处理审批。")
    action_col, judge_col = st.columns(2)
    with action_col:
        if st.button(
            "同步并重新计算确定性指标",
            disabled=not completed,
            width="stretch",
        ):
            evaluate_existing_real_case_run(selected_run_id)
            st.rerun()
    with judge_col:
        if st.button(
            "运行独立 LLM Judge",
            disabled=not completed,
            width="stretch",
        ):
            with st.spinner("模型正在独立评分……"):
                evaluate_existing_real_case_run(
                    selected_run_id,
                    include_llm_judge=True,
                )
            st.rerun()

    deterministic = selected_run.get("deterministic", {})
    if deterministic:
        st.markdown("##### 确定性指标")
        st.dataframe(
            _real_metric_rows(deterministic),
            hide_index=True,
            width="stretch",
        )
    judge = selected_run.get("llm_judge", {})
    if judge:
        st.markdown("##### LLM Judge（不计入确定性指标）")
        st.json(judge)

    st.markdown(f"##### 人工盲评：{blind_label(selected_run_id)}")
    with st.form(f"human_review_{selected_run_id}"):
        score_columns = st.columns(5)
        score_names = [
            ("事实可靠性", "factual_reliability"),
            ("人物一致性", "character_consistency"),
            ("结构可读性", "readability"),
            ("来源透明度", "source_transparency"),
            ("不确定性处理", "uncertainty_handling"),
        ]
        scores = {}
        for column, (label, key) in zip(score_columns, score_names):
            with column:
                scores[key] = st.select_slider(
                    label,
                    options=[1, 2, 3, 4, 5],
                    value=3,
                )
        notes = st.text_area("盲评备注")
        submitted = st.form_submit_button(
            "保存人工评分",
            disabled=not completed,
            width="stretch",
        )
        if submitted:
            create_real_case_human_review(
                selected_run_id,
                blind_label=blind_label(selected_run_id),
                scores=scores,
                notes=notes,
            )
            st.success("人工评分已保存。")
    reviews = list_real_case_human_reviews(selected_run_id)
    if reviews:
        st.dataframe(reviews, hide_index=True, width="stretch")
    st.markdown("##### 质量—成本对照")
    st.dataframe(
        comparison_rows(runs),
        hide_index=True,
        width="stretch",
    )


def render_evaluation_tab() -> None:
    st.subheader("多 Agent 评测与对照")
    st.caption("固定案例验证关键协作契约；项目指标用于比较自研、LangGraph 和单 Agent。")
    cases = list_evaluation_cases()
    st.markdown("### 固定评测案例")
    st.dataframe(cases, hide_index=True, width="stretch")
    real_cases = load_real_evaluation_cases()
    with st.expander(f"查看真实评测输入（{len(real_cases)} 个）"):
        st.dataframe(real_cases, hide_index=True, width="stretch")
    if st.button("运行离线契约评测", type="primary", width="stretch"):
        result = run_contract_evaluation()
        st.success(
            f"评测完成：{result['metrics']['passed']}/"
            f"{result['metrics']['total']} 通过。"
        )

    _render_real_case_evaluation()

    detailed_projects = [
        get_writing_project(item["project_id"])
        for item in list_writing_projects()
    ]
    detailed_projects = [item for item in detailed_projects if item]
    metrics = portfolio_metrics(detailed_projects)
    st.markdown("### 编排器对照")
    if metrics:
        st.dataframe(metrics, hide_index=True, width="stretch")
    else:
        st.info("完成至少一个写作项目后显示对照指标。")
    runs = list_evaluation_runs()
    if runs:
        st.markdown("### 评测历史")
        st.dataframe(
            [
                {
                    "运行ID": item["run_id"],
                    "编排器": item["orchestrator"],
                    "状态": item["status"],
                    "通过率": item["metrics"].get("pass_rate", 0),
                    "时间": item["created_at"],
                }
                for item in runs
            ],
            hide_index=True,
            width="stretch",
        )


def main() -> None:
    metadata_db.init_db()
    render_sidebar()
    st.title("本地 RAG 资料库")
    st.caption("上传本地资料，构建向量库，然后基于资料检索和回答。")

    upload_tab, documents_tab, search_tab, agents_tab, evaluation_tab = st.tabs(
        ["上传", "资料", "检索问答", "写作 Agent", "评测"]
    )
    with upload_tab:
        render_upload_tab()
    with documents_tab:
        render_documents_tab()
    with search_tab:
        render_search_tab()
    with agents_tab:
        render_agents_tab()
    with evaluation_tab:
        render_evaluation_tab()


if __name__ == "__main__":
    main()
