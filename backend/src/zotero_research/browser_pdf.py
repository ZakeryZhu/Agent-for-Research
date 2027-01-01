"""Read bounded PDF bytes supplied by the authorized browser, never cookies."""

import base64
import re
import os
import stat
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4


def _read_task_download(result, nonce, started, check):
    """Read only a fresh, randomly named PDF created for this request."""
    value = result.get("path")
    if not isinstance(value, str) or len(value) > 32768:
        raise ValueError("本次 PDF 下载路径无效，未读取其他文件")
    path = Path(value)
    if (
        not re.fullmatch(r"[a-f0-9]{32}", nonce)
        or not path.is_absolute()
        or path.name != nonce + ".pdf"
        or path.parent.name != "Agent-for-Research"
        or path.is_symlink()
        or path.parent.is_symlink()
    ):
        raise ValueError("本次 PDF 下载路径无效，未读取其他文件")
    check()
    with path.open("rb") as file:
        info = os.fstat(file.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or not 0 < info.st_size <= 32 * 1024 * 1024
            or info.st_size != result.get("size")
            or not started - 2 <= info.st_mtime <= time.time() + 2
        ):
            raise ValueError("本次 PDF 下载文件校验失败")
        data = file.read(32 * 1024 * 1024 + 1)
    try:
        check()
        if len(data) != info.st_size or not data.startswith(b"%PDF-"):
            raise ValueError("下载内容不是 PDF；不能据此判断订阅权限。")
        return data
    finally:
        # Only this request's generated file is temporary. No history or other
        # files are scanned/deleted; leave a changed file alone.
        try:
            now = path.stat()
            if (now.st_ino, now.st_size, now.st_mtime_ns) == (
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
            ):
                path.unlink()
        except OSError:
            pass


def read_browser_pdf(
    binding,
    url,
    title,
    check,
    *,
    request=None,
    from_url=None,
    alternate_titles=(),
    verify_title=True,
):
    args = {"url": url, **({"from_url": from_url} if from_url else {})}
    native_nonce = ""
    if urlsplit(url).hostname == "bar.cnki.net" and from_url:
        native_nonce = uuid4().hex
        args["native_download_id"] = native_nonce
    started = time.time()
    result = (
        request("read_pdf", **args)
        if request
        else binding.request("read_pdf", check, **args)
    )
    if result.get("status") == "native_pdf_ready" and not result.get("error"):
        data = _read_task_download(result, native_nonce, started, check)
    else:
        data = _read_pdf_chunks(binding, result, check)
    return _extract_pdf(data, title, check, alternate_titles, verify_title)


def _read_pdf_chunks(binding, result, check):
    if result.get("error") or result.get("status") != "pdf_ready":
        raise ValueError(
            result.get("error")
            or result.get("message")
            or "全文入口尚未返回 PDF 文件，不能据此判断订阅权限。"
        )
    size, ticket = result.get("size"), result.get("ticket")
    if (
        type(size) is not int
        or not 0 < size <= 32 * 1024 * 1024
        or not isinstance(ticket, str)
    ):
        raise ValueError("PDF 传输大小无效")
    data = bytearray()
    try:
        while len(data) < size:
            check()
            chunk = binding.request("pdf_chunk", check, ticket=ticket, offset=len(data))
            part = base64.b64decode(chunk.get("data", ""), validate=True)
            if not part or len(part) > 384 * 1024 or len(data) + len(part) > size:
                raise ValueError("PDF 传输不完整")
            data.extend(part)
    finally:
        try:
            check()
            binding.request("pdf_release", check, ticket=ticket, timeout=2)
        except Exception:
            pass  # Cancellation must not wait for cleanup; the browser also expires tickets.
    if not data.startswith(b"%PDF-"):
        raise ValueError("返回内容不是 PDF")
    return data


def _extract_pdf(data, title, check, alternate_titles, verify_title):
    check()
    import pypdfium2 as pdfium
    from .pdfium_lock import pypdfium2_lock

    sections, characters, truncated = [], 0, False
    with pypdfium2_lock:
        doc = pdfium.PdfDocument(bytes(data))
        try:
            page_count = len(doc)
            for number in range(min(page_count, 200)):
                check()
                page = doc[number]
                try:
                    textpage = page.get_textpage()
                    try:
                        text = textpage.get_text_range()
                    finally:
                        textpage.close()
                finally:
                    page.close()
                text = text.strip()
                if characters + len(text) > 500000:
                    text = text[: max(0, 500000 - characters)]
                    truncated = True
                if text:
                    sections.append({"title": f"PDF 第 {number + 1} 页", "text": text})
                    characters += len(text)
                if truncated:
                    break
        finally:
            doc.close()
    normal = lambda s: re.sub(r"[^\w\u3400-\u9fff]", "", s).casefold()
    if not sections:
        raise ValueError("PDF 未提取到可读文字，尚未取得正文。")
    first = normal("".join(s["text"] for s in sections[:3]))
    titles = [title, *alternate_titles]
    if verify_title and not any(
        len(normal(t)) >= 8 and normal(t) in first for t in titles
    ):
        raise ValueError("PDF 的前页未核对到目标题名，未将该文件算作这篇文献的正文。")
    # Blank or scanned pages have no text receipt. Never count them as read.
    return sections, truncated or len(sections) != page_count
