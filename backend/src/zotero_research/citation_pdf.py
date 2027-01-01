"""Small, opt-in fallback for open copies. Never send cookies, provider credentials or user URLs."""

import re
import httpx
from .browser_pdf import _extract_pdf


def read_public_pdf(paper, check):
    url = paper.get("pdf_url", "")
    if not re.fullmatch(
        r"https://(?:arxiv\.org/pdf/\d{4}\.\d{4,5}|aclanthology\.org/[\w.-]+\.pdf)", url
    ):
        raise ValueError(
            "索引未提供支持的公开 PDF。请连接浏览器或启用已配置的联网服务以核对原文。"
        )
    check()
    try:
        with httpx.stream("GET", url, timeout=15, follow_redirects=False) as res:
            res.raise_for_status()
            body = bytearray()
            for chunk in res.iter_bytes(65536):
                check()
                body.extend(chunk)
                if len(body) > 24 * 1024 * 1024:
                    raise ValueError("该公开 PDF 超过 24 MiB，未作正文核验。")
    except httpx.HTTPError:
        raise ValueError("未能读取此公开 PDF，请检查可访问的全文入口。") from None
    if not body.startswith(b"%PDF-"):
        raise ValueError("返回的内容不是 PDF，未取得可验证的论文正文。")
    import pypdfium2 as pdfium

    try:
        sections, truncated = _extract_pdf(body, paper["title"], check, [], True)
    except pdfium.PdfiumError:
        raise ValueError("无法解析公开 PDF，未取得可验证的论文正文。") from None
    check()
    paper.update(
        sections=sections,
        body_truncated=truncated,
        fetch_checked=True,
        transport="open_pdf",
    )
