"""Evidence-backed publication layouts found during multi-turn replay."""

from thesis_research.bibliography import extract_frontmatter


def page(text, number=1):
    return {"page": number, "text": text, "method": "native"}


def test_issue_header_without_di_does_not_require_specific_journal_name():
    result = extract_frontmatter(
        [
            page(
                "文学研究 2019 年 4 期 总第405期\n文化记忆的跨境流动\n王小明\n摘要：讨论文化记忆。"
            )
        ],
        "文化记忆的跨境流动",
    )
    assert result["fields"]["year"] == "2019"


def test_osid_publication_mark_between_main_title_and_subtitle():
    result = extract_frontmatter(
        [
            page(
                "第 ３５ 卷 第 ２ 期 某大学学报 Vol. 35 No. 2\n"
                "２０２３ 年 ３ 月 Journal of Literary Studies March, 2023\n"
                "作者简介：王明，博士；李华，讲师。\n"
                "跨语言文化记忆研究 ＯＳＩＤ\n——以小说翻译为例\n"
                "王 明１，李 华２\n（某大学 文学院）\n摘要：讨论文化记忆。"
            )
        ],
        "跨语言文化记忆研究——以小说翻译为例",
    )
    assert result["fields"]["year"] == "2023"
    assert result["fields"]["authors"] == ["王明", "李华"]


def test_complete_byline_is_not_conflicted_by_partial_author_biography():
    result = extract_frontmatter(
        [
            page(
                "文化记忆研究\n张小明 李小华\n摘要：考察文学记忆。\n"
                "作者简介：张小明，教授，研究文化记忆。\n"
                "文章编号：1234-5678（2020）02-0001-05"
            )
        ],
        "文化记忆研究",
    )
    assert result["fields"]["authors"] == ["张小明", "李小华"]
    assert "authors" not in result["conflicts"]


def test_labelled_author_and_translator_preserve_distinct_roles():
    result = extract_frontmatter(
        [
            page(
                "文学评论 2017年第2期\n疾病与文化：论现代小说\n"
                "陈 小 明 著 王 小 华 译\n摘要：讨论现代小说。"
            )
        ],
        "疾病与文化_论现代小说",
    )
    assert result["fields"]["authors"] == ["陈小明"]
    assert result["fields"]["year"] == "2017"


def test_running_author_title_header_and_issue_footer():
    result = extract_frontmatter(
        [
            page("文化记忆研究\n正文。"),
            page(
                "张小明·文化记忆研究\n这一段讨论文化记忆中的历史经验。\n"
                "2020/02·文学论坛·评论",
                2,
            ),
        ],
        "文化记忆研究",
    )
    assert result["fields"]["authors"] == ["张小明"]
    assert result["fields"]["year"] == "2020"


def test_english_submitted_by_and_month_year_degree_cover():
    result = extract_frontmatter(
        [
            page(
                "Memory in Translation\nSubmitted by CHEN Xiaoming\n"
                "A thesis submitted for the degree of Master of Philosophy\n"
                "in December 2019"
            )
        ],
        "Memory in Translation",
    )
    assert result["fields"]["authors"] == ["CHEN Xiaoming"]
    assert result["fields"]["year"] == "2019"


def test_journal_author_footnote_mark_before_body_and_extracted_title_at_end():
    result = extract_frontmatter(
        [
            page(
                "29\n※\n※\n李小明\n首先释题。这里讨论文化记忆与地方经验。\n"
                "材料从历史与文学之间的关系展开。\n"
                "※本文为某研究项目阶段成果。\n文化记忆与地方经验"
            ),
            page(
                "文学评论 2021年第3期\n本文继续讨论地方经验。\n作者简介 ※ 某大学文学院教授",
                2,
            ),
        ],
        "文化记忆与地方经验",
    )
    assert result["fields"]["authors"] == ["李小明"]
    assert result["fields"]["year"] == "2021"


def test_funding_symbol_alone_does_not_confirm_a_displaced_author():
    result = extract_frontmatter(
        [
            page("29\n※\n李小明\n正文。\n※本文为项目成果。\n文化记忆与地方经验"),
            page("文学评论 2021年第3期\n正文。", 2),
        ],
        "文化记忆与地方经验",
    )
    assert "authors" not in result["fields"]


def test_section_label_before_article_is_not_an_author():
    result = extract_frontmatter(
        [
            page("学术研究\n文化记忆与地方经验\n摘要：本文考察文学中的地方经验。"),
            page("文学评论 2021年第3期\n正文。", 2),
        ],
        "文化记忆与地方经验",
    )
    assert "authors" not in result["fields"]


def test_bibliography_year_and_issue_at_page_end_are_not_publication_evidence():
    result = extract_frontmatter(
        [
            page("文化记忆研究\n王小明\n摘要：讨论文学记忆。"),
            page(
                "讨论与结语\n本研究对已有观点作出归纳。\n"
                "参考文献\n[1] 张三. 文学研究[J]. 文学论坛.\n2020/02",
                2,
            ),
        ],
        "文化记忆研究",
    )
    assert "year" not in result["fields"]
