from thesis_research.bibliography import extract_frontmatter


def p(text, number=1):
    return {"page": number, "text": text, "method": "native"}


def test_english_degree_cover_author_year_and_wrapped_title():
    result = extract_frontmatter(
        [
            p(
                "Narrative and Historical\r\nMemory\r\nJane Alexandra Smith\r\n"
                "A thesis submitted in partial fulfilment of the requirements of the\r\n"
                "University of Somewhere for the award of Doctor of Philosophy\r\nPhD English\r\n2022"
            ),
            p("Abstract\n2018\nThe study concerns events in 1953.", 3),
        ],
        "Narrative and Historical Memory",
    )
    assert result["fields"] == {"authors": ["Jane Alexandra Smith"], "year": "2022"}
    assert result["evidence"]["year"][0]["page"] == 1


def test_degree_cover_conflicting_dates_not_silently_selected():
    result = extract_frontmatter(
        [p("Historical Memory\nJane Smith\nA thesis submitted for PhD\n2020\n2022")],
        "Historical Memory",
    )
    assert "year" not in result["fields"]
    assert {x["value"] for x in result["conflicts"]["year"]} == {"2020", "2022"}


def test_journal_byline_and_later_page_publication_header():
    result = extract_frontmatter(
        [
            p("跨文化記憶研究\n张三、李四\n摘要：考察1953年的历史。\n作者简介：张三。"),
            p("外国文学研究 2020 年第 6 期\n正文提到2009年的另一部著作。", 2),
        ],
        "跨文化記憶研究",
    )
    assert result["fields"] == {"authors": ["张三", "李四"], "year": "2020"}
    assert result["evidence"]["year"][0]["page"] == 2


def test_magazine_month_header_and_labelled_byline():
    result = extract_frontmatter(
        [
            p(
                "文化\n2019.08 | CULTURAL STUDIES DIGEST 113\n记忆的跨境流动\n文/王五\n"
                "正文回顾2017年的研究。"
            )
        ],
        "记忆的跨境流动",
    )
    assert result["fields"] == {"authors": ["王五"], "year": "2019"}


def test_traditional_degree_signed_date_not_academic_year_guess():
    cover = p(
        "二零二三至二四學年\n某大學中文（榮譽）文學士學位課程\n《夢與記憶》\n學生：陳小明\n指導老師：李四教授"
    )
    result = extract_frontmatter(
        [cover, p("謝辭\n感謝恩師。\n學生：陳小明\n日期：2024 年 5 月 20 日", 3)],
        "夢與記憶",
    )
    assert result["fields"] == {"authors": ["陳小明"], "year": "2024"}
    assert result["evidence"]["year"][0]["kind"] == "thesis_signed_date"
    assert "year" not in extract_frontmatter([cover], "夢與記憶")["fields"]


def test_other_person_signature_cannot_supply_thesis_date():
    result = extract_frontmatter(
        [
            p("學士學位課程\n夢與記憶\n學生：陳小明"),
            p("作者：李四\n日期：2020 年 3 月 1 日", 3),
        ],
        "夢與記憶",
    )
    assert "year" not in result["fields"]


def test_chinese_numeral_cover_date():
    result = extract_frontmatter(
        [p("博士學位論文\n文化記憶研究\n作者：張三\n二〇二一年六月")], "文化記憶研究"
    )
    assert result["fields"] == {"authors": ["張三"], "year": "2021"}


def test_first_body_years_and_received_dates_never_publication():
    result = extract_frontmatter(
        [
            p("文化記憶研究\n张三\n摘要：2017年重要事件。\n收稿日期:2018-01-02"),
            p("参考文献：某刊2016年第3期\n正文讨论2020年。", 2),
        ],
        "文化記憶研究",
    )
    assert result["fields"] == {"authors": ["张三"]}


def test_unlabelled_short_line_under_book_title_is_not_author():
    result = extract_frontmatter(
        [p("文化記憶研究\n历史背景\n有关文化的历史背景。")], "文化記憶研究"
    )
    assert result["fields"] == {}


def test_explicit_thesis_frontmatter_does_not_collect_bare_year_in_other_chapter():
    result = extract_frontmatter(
        [
            p("Some Study\nA thesis submitted for the degree of Doctor of Philosophy"),
            p("2025\nAn unrelated event.", 4),
        ],
        "Some Study",
    )
    assert "year" not in result["fields"]


def test_degree_mentioned_in_abstract_does_not_make_an_article_a_thesis_cover():
    result = extract_frontmatter(
        [
            p(
                "Some Study\nJane Smith\nAbstract\n"
                "The author submitted a PhD thesis and studies the period below.\n2022"
            )
        ],
        "Some Study",
    )
    assert "year" not in result["fields"]


def test_conflicting_journal_mastheads_remain_explicitly_unresolved():
    result = extract_frontmatter(
        [
            p("文化記憶研究\n张三\n摘要：讨论文化。"),
            p("外国文学研究 2020年第6期\n正文。", 2),
            p("外国文学研究 2021年第1期\n正文。", 3),
        ],
        "文化記憶研究",
    )
    assert "year" not in result["fields"]
    assert len(result["conflicts"]["year"]) == 2
