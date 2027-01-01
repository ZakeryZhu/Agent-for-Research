"""Whole-paper requests: advance only on actual text supplied to the model."""

import json
import re


def requested(question):
    """Exclude metadata, exact-quote lookups, and explicit partial-reading requests."""
    if re.search(
        r"不(?:必|需要|要|用|需)|无需|别|禁止|do not|don't|without|no need to",
        question,
        re.I,
    ):
        question = re.sub(
            r"(?:不(?:必|需要|要|用|需)|无需|别|禁止|do not|don't|without|no need to)"
            r"[^，。；,;.!?\n]{0,13}?(?:全文|通读|精读|读完|full[- ]?text|entire paper)",
            "",
            question,
            flags=re.I,
        )
    return bool(
        re.search(
            r"通读|读完|精读|阅读全文|全部正文|完整(?:地)?(?:阅读|读|解读)|"
            r"全文(?:讲解|解读|分析|概述|阅读|总结|翻译)|"
            r"(?:讲解|解读|阅读|读|看|分析|概述|总结|细读|梳理|讲讲|解释|翻译).{0,16}(?:全文|整篇|全部正文|原文|正文)|"
            r"(?:全文|原文|整篇).{0,15}(?:讲讲|讲解|分析|读完|概述|总结|解释)|"
            r"(?:(?:read|explain|summari[sz]e|analy[sz]e|translate|review).{0,40}"
            r"(?:in full|full[- ]?text|(?:full|whole|entire|complete) (?:article|paper|study|document)))|"
            r"(?:full[- ]?text|entire paper).{0,30}(?:explain|summari[sz]e|read|analysis)",
            question,
            re.I,
        )
    )


def missing(reader, source):
    return [
        i
        for i in range(len(reader.pages.get(source, [])))
        if (source, i) not in reader.delivered
    ]


def issued_continuation(reader, selected, args):
    """Only accept the next unread page of the same selected full text."""
    source = args.get("source")
    cursor = args.get("cursor")
    if (
        not selected
        or source != selected
        or not isinstance(cursor, str)
        or not cursor
        or any(args.get(k) for k in ("purpose", "section", "query", "outline"))
    ):
        return False
    left = missing(reader, source)
    return bool(left and reader.issued.get(cursor) == (source, left[0]))


def unsupported_claim(reader, answer):
    """A search result or an abstract alone cannot establish full-text coverage."""
    if not reader.task_exposed or any(
        s in reader.task_exposed for s, _ in reader.delivered
    ):
        return False
    return bool(
        re.search(
            r"(?<![没未不])(?:已(?:经)?|我)(?:仔细|完整|全部)?(?:读完|通读|读过全文|阅读了全文|看完全文|读了全文)|"
            r"\bI (?:have )?(?:read|reviewed) (?:the )?(?:whole|full|entire)\b",
            answer,
            re.I,
        )
    )


def packet(reader, source, result):
    """Deliver in order, even when the first tool call selected the conclusion."""
    pages = reader.pages.get(source)
    if not pages or source not in reader.exposed:
        return result
    left = missing(reader, source)
    if not left:
        return result | {"text_coverage": "all_available_passages_delivered"}
    items = []
    budget = 12000
    for i in left:
        page = pages[i]
        cost = len(reader._tokens(page["text"]))
        if items and cost > budget:
            break
        budget -= cost
        items.append(
            dict(
                source=source,
                passage=page | {"kind": "正文"},
                page_cursor=reader._cursor(source, i),
                next_cursor=reader._cursor(source, i + 1),
            )
        )
        if len(items) == 48:
            break
    return {
        "source": source,
        "full_reading": items,
        "available_parts": len(pages),
        "body_truncated": bool(reader.papers[source].get("body_truncated")),
        "remaining_parts": len(left) - len(items),
        "next_cursor": reader._cursor(source, left[len(items)])
        if len(items) < len(left)
        else None,
    }


def fit(reader, payload, capacity, batch):
    """Fit only whole text fragments. Never acknowledge a dropped or shortened fragment."""
    source = payload["source"]
    missing_ids = {i for i in missing(reader, source) if f"{source}:{i}" not in batch}
    chosen = []
    out: dict = dict(payload, full_reading=chosen)
    room = capacity - len(reader._tokens(json.dumps(out, ensure_ascii=False))) - 100
    for entry in payload["full_reading"]:
        key = reader.issued.get(entry.get("page_cursor"))
        if not key or key[0] != source or key[1] not in missing_ids:
            continue
        passage = entry["passage"]
        if passage["text"] != reader.pages[source][key[1]]["text"]:
            continue
        size = len(reader._tokens(json.dumps(entry, ensure_ascii=False))) + 3
        if size > room:
            break
        room -= size
        chosen.append(entry)
        missing_ids.remove(key[1])
        batch[entry["page_cursor"]] = len(reader._tokens(passage["text"]))
    out.update(
        remaining_parts=len(missing_ids),
        next_cursor=reader._cursor(source, min(missing_ids)) if missing_ids else None,
    )
    if missing_ids:
        out["status"] = (
            "全文未全部交付。用同一 source 再次调用 read_online_paper 补齐缺段。"
        )
    elif out["body_truncated"]:
        out["status"] = "原始材料有截断或缺页，只能说明已读取可用片段。"
    else:
        out["status"] = "该来源全部可用正文已提供，可依据原文回答。"
    return out


def targets(reader, answer, selected, reads, opened):
    """Never drop an intended paper merely because the user said 'one'."""
    if selected:
        return [selected]
    sources = list(dict.fromkeys([*reads, *opened]))
    if not sources:
        sources = [
            key
            for key in reader.task_exposed
            if key in answer and reader.papers.get(key, {}).get("sections")
        ]
    return sources


def gaps(reader, sources):
    result = []
    for source in dict.fromkeys(sources):
        pages = reader.pages.get(source, [])
        if not pages:
            # Opening a verified file is not delivery. Do not trigger network
            # access from this audit just to build the local page layout.
            count = len(reader.papers.get(source, {}).get("sections", []))
            if count:
                result.append(
                    {
                        "source": source,
                        "remaining": count,
                        "total": count,
                        "next_section": 1,
                        "incomplete_source": False,
                        "not_started": True,
                    }
                )
            continue
        left = missing(reader, source)
        cut = bool(reader.papers[source].get("body_truncated"))
        if left or cut:
            result.append(
                {
                    "source": source,
                    "remaining": len(left),
                    "total": len(pages),
                    "next_section": pages[left[0]]["section"] if left else None,
                    "incomplete_source": cut,
                }
            )
    return result


def incomplete(question, outstanding):
    summary = ", ".join(
        f"{g['source']} {g['total'] - g['remaining']}/{g['total']}" for g in outstanding
    )
    if re.search("[一-鿿]", question):
        return (
            f"无法确认已读完整正文。已交付的正文片段为 {summary}。"
            "仍有未读片段、缺页或原文截断，本轮无法提供完整解读。"
        )
    return (
        f"Full text coverage could not be verified. Delivered passages: {summary}. "
        "Some passages were missing, unread or truncated."
    )
