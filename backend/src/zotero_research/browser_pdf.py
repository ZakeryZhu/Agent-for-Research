"""Read bounded PDF bytes supplied by the authorized browser, never cookies."""

import base64
import re


def read_browser_pdf(
    binding, url, title, check, *, request=None, from_url=None, alternate_titles=()
):
    args = {"url": url, **({"from_url": from_url} if from_url else {})}
    result = (
        request("read_pdf", **args)
        if request
        else binding.request("read_pdf", check, **args)
    )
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
    first = normal("".join(s["text"] for s in sections[:3]))
    titles = [title, *alternate_titles]
    if not any(len(normal(t)) >= 8 and normal(t) in first for t in titles):
        raise ValueError("PDF 的前页未核对到目标题名，未将该文件算作这篇文献的正文。")
    return sections, truncated or page_count > 200
