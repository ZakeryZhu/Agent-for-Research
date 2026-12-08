"""Offline checks for answer guidance without post-processing model prose."""

import pytest

from test_prompt_cache_layout import CapturedModel, answer, call, prepare, prefix
from test_research import CHUNK_ID


@pytest.mark.parametrize("forced", [False, True])
def test_answer_guidance_reaches_normal_and_forced_turns_without_stripping_prose(
    tmp_path, forced
):
    # Academic qualifications and explicitly requested scope explanations remain
    # model prose. A presentation rule must never turn into a heading/text filter.
    prose = (
        "作者认为内因果组织了叙事。仅凭这一段不能确认其适用于全部作品。\n\n"
        "## 文献自身的研究局限\n作者的例证仅来自所列作品。\n\n"
        "## 核查范围与限制\n按你的要求说明：此判断依据当前选定文献。"
    )
    model = CapturedModel([call("search", {"query": "内因果"}, "read"), answer(prose)])
    question = "解释作者结论，并说明文献自身的研究局限与本次核查范围。"
    _, _, task, agent = prepare(
        tmp_path, model, question=question, model_call_limit=2 if forced else 10
    )
    outcome = agent.run(task, question, context={"text": "", "source_chunk_ids": []})

    assert outcome["status"] == "completed"
    assert len(model.requests) == 2
    assert prefix(model.requests[0]) == prefix(model.requests[1])
    for request in model.requests:
        guidance = request["messages"][0].content
        assert "不例行添加“核查范围与限制”“本轮证据边界”等独立章节" in guidance
        assert "紧随该结论简短说明；不得省略必要限定" in guidance
        assert "用户明确询问检索方法、核查范围或局限时，按需展开" in guidance
    assert prose in outcome["result"]
    assert CHUNK_ID in outcome["result"]
    if forced:
        assert model.requests[-1]["tools"] == model.requests[0]["tools"]
        assert (
            "不复述检索流程或工具停止原因" in model.requests[-1]["messages"][-1].content
        )
    else:
        assert model.requests[-1]["tools"]
