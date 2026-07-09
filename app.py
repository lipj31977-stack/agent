from __future__ import annotations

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
    ArticleRequest,
    create_writing_project,
    delete_writing_project,
    get_writing_project,
    get_agent_definition,
    list_writing_projects,
    retry_writing_project,
    run_writing_project,
)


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
                result = run_writing_project(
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
        if result.status == "completed":
            st.success("人物文章已经完成并保存。")
        else:
            st.warning("人物文章已经生成，但存在资料或引用警告。")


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

    if project["steps"]:
        st.markdown("#### Agent 执行记录")
        step_rows = [
            {
                "步骤": step["step_id"],
                "Agent": get_agent_definition(step["agent_id"]).name,
                "状态": _writing_status_label(step["status"]),
                "尝试次数": step["attempt_count"],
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
                elif step["error_message"]:
                    st.error(step["error_message"])
                else:
                    st.caption("该步骤尚未产生输出。")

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
            project_id = create_writing_project(request)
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


def main() -> None:
    metadata_db.init_db()
    render_sidebar()
    st.title("本地 RAG 资料库")
    st.caption("上传本地资料，构建向量库，然后基于资料检索和回答。")

    upload_tab, documents_tab, search_tab, agents_tab = st.tabs(["上传", "资料", "检索问答", "写作 Agent"])
    with upload_tab:
        render_upload_tab()
    with documents_tab:
        render_documents_tab()
    with search_tab:
        render_search_tab()
    with agents_tab:
        render_agents_tab()


if __name__ == "__main__":
    main()
