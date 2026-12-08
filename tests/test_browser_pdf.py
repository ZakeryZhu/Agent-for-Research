import base64
from pathlib import Path

import pytest
from zotero_research.browser_pdf import read_browser_pdf


class PDFBinding:
    def __init__(self, data):
        self.data, self.calls = data, []

    def request(self, action, check, **args):
        check()
        self.calls.append((action, args))
        if action == "read_pdf":
            return {"status": "pdf_ready", "size": len(self.data), "ticket": "test"}
        if action == "pdf_chunk":
            offset = args["offset"]
            return {
                "data": base64.b64encode(
                    self.data[offset : offset + 384 * 1024]
                ).decode()
            }
        return {"released": True}


def test_browser_pdf_extracts_real_text_and_releases_bytes():
    data = (Path(__file__).parent / "mac_fixtures/native-table.pdf").read_bytes()
    binding = PDFBinding(data)
    sections, truncated = read_browser_pdf(
        binding, "https://example.com/paper.pdf", "Mac 研究流程测试", lambda: None
    )
    assert "256" in sections[0]["text"] and "128" in sections[0]["text"]
    assert not truncated
    assert binding.calls[-1] == ("pdf_release", {"ticket": "test", "timeout": 2})


def test_browser_pdf_does_not_assign_another_papers_body():
    binding = PDFBinding(
        (Path(__file__).parent / "mac_fixtures/native-table.pdf").read_bytes()
    )
    with pytest.raises(ValueError, match="未核对到目标题名"):
        read_browser_pdf(
            binding,
            "https://example.com/paper.pdf",
            "An unrelated publication",
            lambda: None,
        )


def test_browser_pdf_rejects_html_download_response():
    binding = PDFBinding(b"<html>Sign in</html>")
    with pytest.raises(ValueError, match="不是 PDF"):
        read_browser_pdf(
            binding, "https://example.com/paper.pdf", "Research evidence", lambda: None
        )


def test_cancelled_pdf_does_not_wait_for_cleanup_command():
    binding = PDFBinding(b"%PDF-test")

    def check():
        if any(action == "pdf_chunk" for action, _ in binding.calls):
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        read_browser_pdf(
            binding, "https://example.com/paper.pdf", "Research evidence", check
        )
    assert all(action != "pdf_release" for action, _ in binding.calls)
