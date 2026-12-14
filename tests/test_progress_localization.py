"""Check the actual progress sentences sent to both chat interfaces."""

import json
from pathlib import Path
import re
import subprocess

from thesis_research.workspace import REASONS, progress_text, status_text


def render(messages):
    script = """
        require('./plugin/i18n.js');
        const messages = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
        const render = lang => {
            ZRAI18n.init(lang);
            return messages.map(text => ZRAI18n.t(text));
        };
        console.log(JSON.stringify([render('en-US'), render('zh-CN')]));
    """
    english, chinese = json.loads(
        subprocess.check_output(
            ["node", "-e", script],
            input=json.dumps(messages).encode(),
            cwd=Path(__file__).resolve().parents[1],
        )
    )
    assert chinese == messages
    return english


def progress(action, **details):
    return progress_text({"action": action, "details": details})


def test_client_and_source_progress():
    messages = [progress("客户端工具"), progress("客户端状态")]
    messages.extend(
        progress("已交付在线正文片段", source="〔网12〕", kind=kind)
        for kind in ("正文", "结论", "网页正文", "摘要")
    )
    english = render(messages)
    assert "reading papers" in english[0]
    assert "Connecting" in english[1]
    assert all("12" in text for text in english[2:])
    assert len(set(english)) == len(messages)
    assert not re.search(r"[\u3400-\u9fff]", " ".join(english))


def test_task_panel_status_including_standalone_rate_limits():
    messages = [status_text({"status": state}) for state in ("completed", "running")]
    messages.extend(
        status_text({"status": "failed", "end_reason": key}) for key in REASONS
    )
    for failure in ({}, {"provider_message": "Rate limit reached."}):
        messages.append(
            status_text(
                {
                    "status": "failed",
                    "end_reason": "model_rate_limited",
                    "safety": {
                        "model_failure": {"rate_limit_kind": "tokens", **failure}
                    },
                }
            )
        )
    english = render(messages)
    assert not re.search(r"[\u3400-\u9fff]", " ".join(english))
    assert all("HTTP 429" in text for text in english[-2:])
    assert english[-1].endswith("Rate limit reached.")


def test_rate_limit_progress_translates_only_program_text():
    messages = []
    for kind in ("quota", "tokens", "requests", "concurrency", "unknown"):
        for detail in ({}, {"provider_code": "RPM"}, {"provider_message": "Retry."}):
            info = {"rate_limit_kind": kind, **detail}
            messages.append(
                progress(
                    "模型限流等待", delay_seconds=2.5, attempt=2, max_retries=5, **info
                )
            )
            for reason in (
                "account_quota",
                "public_answer_started",
                "task_time_remaining",
                "retry_limit",
            ):
                messages.append(
                    progress("限流重试停止", reason=reason, retries=5, **info)
                )
    diagnostic = "新聊天。正在生成回答…"
    messages.append(
        progress(
            "限流重试停止", provider_message=diagnostic, reason="retry_limit", retries=4
        )
    )
    english = render(messages)
    for original, text in zip(messages, english, strict=True):
        assert "HTTP 429" in text
        assert not re.search(r"[\u3400-\u9fff]", text.replace(diagnostic, "")), text
        if "2.5 秒" in original:
            assert "2/5" in text and "2.5" in text
        for value in ("RPM", "Retry.", diagnostic):
            if value in original:
                assert value in text
        assert "Retry.." not in text
