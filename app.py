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
    build_workflow_blueprint,
    get_agent_definition,
    list_agent_definitions,
)
from src.writing_agents.workflow import format_workflow_blueprint_markdown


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
        submit = st.button("上传并入库", type="primary", use_container_width=True)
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
    st.dataframe(table_rows, hide_index=True, use_container_width=True)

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

    if st.button("重建全部资料索引", disabled=not documents, use_container_width=True):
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
    run_answer = col_answer.button("生成回答", type="primary", use_container_width=True)
    run_retrieve = col_retrieve.button("只检索片段", use_container_width=True)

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


def _agent_runtime_status(agent_id: str, has_indexed_docs: bool) -> str:
    if agent_id == "chief_editor":
        return "已定义，待接入 Qwen 执行"
    if agent_id in {"researcher", "character_curator"}:
        return "RAG 可用，待执行" if has_indexed_docs else "缺少已入库资料"
    if agent_id == "writer":
        return "待写作计划和调研结果"
    if agent_id == "illustrator":
        return "待文章初稿"
    if agent_id == "reviewer":
        return "待文章和插图方案"
    return "已定义"


def render_agents_tab() -> None:
    st.subheader("写作 Agent 工作台")
    st.caption("当前页面展示 agent 定义和工作流蓝图。它还不会真正调用 Qwen 执行写作任务。")

    documents = metadata_db.list_documents()
    indexed_options = _document_options(documents)
    has_indexed_docs = bool(indexed_options)
    agents = list_agent_definitions()

    col_agents, col_docs, col_mode = st.columns([1, 1, 1])
    col_agents.metric("已定义 Agent", len(agents))
    col_docs.metric("可用资料", len(indexed_options))
    col_mode.metric("执行模式", "蓝图展示")

    st.markdown("### Agent 状态")
    status_rows = [
        {
            "Agent": agent.name,
            "ID": agent.agent_id,
            "状态": _agent_runtime_status(agent.agent_id, has_indexed_docs),
            "工具": "，".join(agent.tools) if agent.tools else "无",
            "输出": "，".join(agent.outputs),
        }
        for agent in agents
    ]
    st.dataframe(status_rows, hide_index=True, use_container_width=True)

    with st.expander("查看每个 Agent 的职责和失败模式"):
        for agent in agents:
            st.markdown(f"#### {agent.name}")
            st.write(agent.responsibility)
            st.caption(f"输入：{'，'.join(agent.inputs)}")
            st.caption(f"输出：{'，'.join(agent.outputs)}")
            st.caption(f"常见失败模式：{'，'.join(agent.failure_modes)}")

    st.divider()
    st.markdown("### 生成本次文章工作流")
    with st.form("agent_workflow_form"):
        topic = st.text_input("文章主题", value="多 Agent 写作系统如何从本地 RAG 开始")
        col_type, col_audience = st.columns([1, 1])
        article_type = col_type.selectbox("文章类型", ["长文", "教程", "项目复盘", "人物故事", "观点分析"], index=0)
        audience = col_audience.text_input("目标读者", value="第一次做多 agent 项目的学习者")
        style = st.text_input("写作风格", value="清晰、直接、有依据")
        word_count = st.number_input("目标字数", min_value=500, max_value=10000, value=2000, step=500)
        characters_raw = st.text_input("主要人物", placeholder="多个名字用逗号、顿号或换行分隔")
        selected_docs = st.multiselect(
            "资料范围",
            options=list(indexed_options.keys()),
            format_func=lambda doc_id: indexed_options[doc_id],
            placeholder="默认由后续调研 Agent 检索全部已入库资料",
        )
        notes = st.text_area("补充要求", height=90, placeholder="例如：重点讲工程落地，不要写成营销文。")
        submitted = st.form_submit_button("生成工作流蓝图", type="primary", use_container_width=True)

    if not submitted:
        st.info("填写主题后生成工作流蓝图，就可以看到每个 agent 在本次文章中的工作安排。")
        return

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
    blueprint = build_workflow_blueprint(request)

    st.markdown("### 本次工作流状态")
    step_rows = []
    for index, step in enumerate(blueprint.steps, start=1):
        agent = get_agent_definition(step.agent_id)
        step_rows.append(
            {
                "顺序": index,
                "步骤": step.step_id,
                "Agent": agent.name,
                "当前状态": "已规划，待执行",
                "任务": step.description,
                "输出": "，".join(step.expected_outputs),
            }
        )
    st.dataframe(step_rows, hide_index=True, use_container_width=True)

    with st.expander("查看 Markdown 工作流蓝图", expanded=True):
        st.markdown(format_workflow_blueprint_markdown(blueprint))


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
