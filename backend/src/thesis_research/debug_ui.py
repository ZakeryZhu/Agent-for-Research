from __future__ import annotations

import queue
import shutil
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import gradio as gr


from .service import ResearchService
from rag_chunking.docling_parser import file_sha256, stable_document_id


from .presentation import (
    display_status as display_status,
    queue_pdf_uploads as queue_pdf_uploads,
    format_agent_answer as format_agent_answer,
    format_work_log as format_work_log,
    format_response as format_response,
)

CHAT_ASSETS = Path(__file__).with_name("chat_assets")
APP_CSS = (CHAT_ASSETS / "chat.css").read_text(encoding="utf-8")


def build_app(service: ResearchService | None = None) -> gr.Blocks:
    import gradio as gr  # Only the legacy developer entry point needs Gradio.

    service = service or ResearchService()

    def library_list() -> str:
        rows = service.rag.list_documents()
        if not rows:
            return "知识库暂无文献。"
        lines = [
            "| 文献 | Document ID | 状态 | Chunk | 表格 | 图片 |",
            "|---|---|---|---:|---:|---:|",
        ]
        for row in rows:
            document_id = row["document_id"]
            lines.append(
                f"| {row['document_name'].replace('|', ' ')} | `{document_id}` | {row['status']} | {row['chunk_count']} | "
                f"{len(service.rag.list_tables(document_id))} | {len(service.rag.list_images(document_id))} |"
            )
        return "\n".join(lines)

    def ingest_uploads(files: list[str] | None):
        if not files:
            yield "请先上传 PDF。", library_list()
            return
        messages: list[str] = []
        for source_name in files:
            source = Path(source_name)
            name = source.name
            try:
                with source.open("rb") as stream:
                    signature = stream.read(5)
                if source.suffix.lower() != ".pdf" or signature != b"%PDF-":
                    raise ValueError("文件不是有效的 PDF")
                sha = file_sha256(source)
                document_id = stable_document_id(sha)
                existing = service.rag.metadata.get_document(document_id)
                if (
                    existing
                    and existing["status"] == "ready"
                    and service.rag._vector_count(
                        document_id, existing["ingestion_fingerprint"]
                    )
                    == existing["chunk_count"]
                ):
                    messages.append(f"**{name}**：已存在，未重复解析或向量化。")
                    yield "\n\n".join(messages), library_list()
                    continue
                destination = (
                    service.rag.config.data_dir / "library" / document_id / name
                )
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                updates: queue.Queue[tuple[str, Any]] = queue.Queue()

                def worker() -> None:
                    try:
                        outcome = service.rag.ingest_document(
                            destination,
                            progress=lambda stage: updates.put(("progress", stage)),
                        )
                        updates.put(("done", outcome))
                    except Exception as exc:
                        updates.put(("error", f"{type(exc).__name__}: {exc}"))

                thread = threading.Thread(target=worker, daemon=True)
                thread.start()
                yield (
                    "\n\n".join(messages + [f"**{name}**：等待入库……"]),
                    library_list(),
                )
                while True:
                    kind, value = updates.get()
                    if kind == "progress":
                        yield (
                            "\n\n".join(messages + [f"**{name}**：{value}"]),
                            library_list(),
                        )
                    elif kind == "done":
                        messages.append(
                            f"**{name}**：{value['status']}；Document ID `{value['document_id']}`；"
                            f"Chunk {value['chunk_count']}，表格 {value.get('table_count', 0)}，图片 {value.get('image_count', 0)}；可检索。"
                        )
                        yield "\n\n".join(messages), library_list()
                        break
                    else:
                        messages.append(
                            f"**{name}**：入库失败：{value}。原始 PDF 已保留，可重试。"
                        )
                        yield "\n\n".join(messages), library_list()
                        break
            except Exception as exc:
                messages.append(f"**{name}**：入库失败：{type(exc).__name__}: {exc}")
                yield "\n\n".join(messages), library_list()
        yield "\n\n".join(messages), library_list()

    def enqueue_and_clear(existing: list[str] | None, uploaded: list[str] | None):
        paths, label = queue_pdf_uploads(existing, uploaded)
        return paths, label, None

    with gr.Blocks(title="博士论文agent", fill_width=True) as demo:
        gr.HTML(
            html_template=(CHAT_ASSETS / "chat.html").read_text(encoding="utf-8"),
            js_on_load="import('/workspace/assets/chat.js').then(module => module.mount(element));",
            apply_default_css=False,
            elem_id="chat-workspace",
        )
        with gr.Group(elem_id="workspace-library"):
            gr.HTML(
                '<div class="library-header"><strong>文献库管理</strong><button type="button" id="open-library-assets">浏览图表</button><button type="button" id="close-library">返回聊天</button></div>'
            )
            upload_queue = gr.State([])
            upload = gr.File(
                label="拖拽 PDF 到这里（可多选；可分批添加）",
                file_count="multiple",
                type="filepath",
            )
            pending_files = gr.Markdown(
                "待入库列表为空。可一次选择多份 PDF，也可逐份拖入。"
            )
            gr.Markdown(
                "接收后上方上传框会自动清空；已接收的文件以“待入库”列表为准。只有 PDF 会加入列表。"
            )
            clear_uploads = gr.Button("清空待入库列表")
            start_ingestion = gr.Button("开始入库", variant="primary")
            ingestion_status = gr.Markdown("等待上传。")
            with gr.Accordion("已入库文献（点击展开或收起）", open=False):
                documents = gr.Markdown(library_list(), elem_id="library-documents")
                refresh_documents = gr.Button("刷新文献列表")
            upload.upload(
                enqueue_and_clear,
                [upload_queue, upload],
                [upload_queue, pending_files, upload],
            )
            clear_uploads.click(
                lambda: (
                    [],
                    "待入库列表为空。可一次选择多份 PDF，也可逐份拖入。",
                    None,
                ),
                outputs=[upload_queue, pending_files, upload],
            )
            start_ingestion.click(
                ingest_uploads, upload_queue, [ingestion_status, documents]
            )
            refresh_documents.click(library_list, outputs=documents)
    return demo
