import base64
from pathlib import Path

import pytest
from zotero_research.browser_pdf import read_browser_pdf


def test_native_browser_download_reads_real_pdf_and_removes_only_task_file(tmp_path):
    folder = tmp_path / "Agent-for-Research"
    folder.mkdir()
    unrelated = folder / "user-document.pdf"
    unrelated.write_bytes(b"user data")
    downloads = []

    def request(action, **args):
        assert action == "read_pdf"
        nonce = args["native_download_id"]
        assert len(nonce) == 32
        file = folder / (nonce + ".pdf")
        file.write_bytes(
            (Path(__file__).parent / "mac_fixtures/native-table.pdf").read_bytes()
        )
        downloads.append(file)
        return {
            "status": "native_pdf_ready",
            "path": str(file),
            "size": file.stat().st_size,
        }

    sections, truncated = read_browser_pdf(
        None,
        "https://bar.cnki.net/bar/download/order?id=observed",
        "Mac 研究流程测试",
        lambda: None,
        request=request,
        from_url="https://kns.cnki.net/kcms2/article/abstract?v=paper",
    )
    assert "256" in sections[0]["text"] and not truncated
    assert not downloads[0].exists()
    assert unrelated.read_bytes() == b"user data"


@pytest.mark.parametrize(
    "failure", ["wrong_name", "wrong_folder", "old", "size", "html", "no_nonce"]
)
def test_native_download_rejects_unrelated_stale_and_invalid_files(tmp_path, failure):
    import os
    import time
    from zotero_research.browser_pdf import _read_task_download

    nonce = "a" * 32
    folder = tmp_path / ("Other" if failure == "wrong_folder" else "Agent-for-Research")
    folder.mkdir()
    file = folder / (("b" * 32 if failure == "wrong_name" else nonce) + ".pdf")
    file.write_bytes(b"<html>not a PDF</html>" if failure == "html" else b"%PDF-test")
    if failure == "old":
        os.utime(file, (time.time() - 3600, time.time() - 3600))
    result = {"path": str(file), "size": file.stat().st_size + (failure == "size")}
    with pytest.raises(ValueError):
        _read_task_download(
            result, "" if failure == "no_nonce" else nonce, time.time(), lambda: None
        )
    if failure != "html":
        assert file.exists(), "Never delete an unvalidated/unrelated file"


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
