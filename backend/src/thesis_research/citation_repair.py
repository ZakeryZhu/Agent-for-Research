"""Final-draft checks and bounded repair instructions; never manufacture reads."""

import json
import re

CHUNK = re.compile(r"doc_[0-9a-f]{16}_chunk_\d{4,}")
PLACEHOLDER = re.compile(r"\[未核实 Chunk ID\]|〔来源待核对〕|（书目信息待核）")


def body_of(answer):
    return re.split(r"(?im)^\s*SOURCES\s*:", answer, maxsplit=1)[0]


def inspect_draft(answer, references, focus=None):
    body = body_of(answer)
    cited = set(CHUNK.findall(body))
    valid = {r["chunk_id"] for r in references}
    issues = {}
    if cited - valid:
        issues["unverified_chunk_ids"] = sorted(cited - valid)
    if PLACEHOLDER.search(body):
        issues["unresolved_placeholders"] = True
    if focus and focus["source_only"] and focus["exact"]:
        selected = {cid.rsplit("_chunk_", 1)[0] for cid in focus["chunk_ids"]}
        extra = sorted({cid.rsplit("_chunk_", 1)[0] for cid in cited} - selected)
        online = set(re.findall(r"〔网\d+〕", body)) - set(focus["online_sources"])
        if extra or online:
            issues["outside_selected_passage"] = extra + sorted(online)
    return issues


def repair_instruction(issues, focus, available):
    return (
        "交稿前引用核验未通过。上一条是待修订草稿，不是新的用户问题。\n"
        + json.dumps(issues, ensure_ascii=False)
        + "\n"
        + "未核实编号不能直接改成作者年份，也不能只删掉引用符号保留未经支持的论断。"
        "当前范围内可回读的具体编号："
        + json.dumps(available, ensure_ascii=False)
        + "。"
        "先用 get_chunk 等现有工具按需补读，核对这些段落是否确实支持该句；"
        "记录“已读取”只能由实际工具交付建立。读取失败、范围不允许或原文不支持时，"
        "修正或省去对应论断；必要缺口简短说明。不要更换成仅主题相似的另一文献。"
        "保留已经正确的内容，最后只交付修订后的完整回答，不输出核验流水账。"
        + (
            "\n当前选区与对应原稿定位："
            + json.dumps(focus, ensure_ascii=False)
            + (
                "\n只回答这次选区的出处，删除夹带的其他段落出处。原稿关联若错误，须用实际读取的原文解释纠正依据。"
                if focus.get("source_only")
                else "\n保留本次选中的问答对象，按用户本次要求修订，不转向最近一轮其他话题，也不要把扩写任务缩成只列出处。"
            )
            if focus
            else ""
        )
    )


def safe_partial(answer, issues):
    """Omit entire unverified paragraphs, not just their warning/citation marks."""
    invalid = set(issues.get("unverified_chunk_ids", []))
    outside = set(issues.get("outside_selected_passage", []))
    kept = []
    for block in re.split(r"\n\s*\n", body_of(answer)):
        ids = set(CHUNK.findall(block))
        if ids & invalid or PLACEHOLDER.search(block):
            continue
        if any(cid.rsplit("_chunk_", 1)[0] in outside for cid in ids):
            continue
        if any(source in block for source in outside if source.startswith("〔网")):
            continue
        kept.append(block)
    # Source-identification failures must not leave another paper's heading or
    # unattributed explanation looking like the answer to the selected quote.
    if outside:
        return "这段选中文字的出处尚未完成一致性核验，当前不能给出可靠的归属。已保留核查记录。"
    return (
        "\n\n".join(kept).strip()
        + "\n\n部分引文未能完成原文核验，相应论断暂未列入本次答复。"
    )
