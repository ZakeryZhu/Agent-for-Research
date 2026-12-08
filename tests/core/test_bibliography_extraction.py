import copy
import sqlite3
from contextlib import contextmanager

from thesis_research.bibliography import clean_title, extract_frontmatter
from zotero_research.bibliography import BibliographyResolver


def page(text, n=1, method="native"):
    return dict(page=n, text=text, method=method)


def test_thesis_date_not_historical_event_reference_or_student_number():
    pages = [
        page(
            "2018届研究生博士学位论文\n语言研究\n学号：201612345\n学位申请人：张三\n2018 年 5 月"
        ),
        page("摘要\n2012年某事件。1953年提出理论。\n参考文献\n李四.其他论文.2010", 5),
    ]
    result = extract_frontmatter(pages, "语言研究")
    assert result["fields"] == dict(authors=["张三"], year="2018")
    assert result["evidence"]["year"][0]["page"] == 1
    assert result["evidence"]["authors"][0]["text"] == "学位申请人:张三"


def test_ocr_author_split_across_lines_and_edition_not_printing_date():
    result = extract_frontmatter(
        [
            page("语言研究\n李\n四\n著", method="ocr"),
            page(
                "图书在版编目(CIP)数据\n语言研究/李四著.出版地:某出版社,2012\nISBN 12345\n"
                "版\n次:2012年9月第1版\n2018年9月第5次印刷",
                4,
                "ocr",
            ),
        ],
        "语言研究",
    )
    assert result["fields"] == dict(authors=["李四"], year="2012")
    assert result["evidence"]["year"][0]["method"] == "ocr"
    assert result["evidence"]["year"][0]["kind"] == "edition_date"


def test_ambiguous_edition_dates_are_not_guessed_and_no_wrong_title():
    pages = [page("语言研究\nISBN 12345\n2012年9月第1版\n2019年1月第2版")]
    result = extract_frontmatter(pages, "语言研究")
    assert "year" not in result["fields"] and len(result["conflicts"]["year"]) == 2
    assert extract_frontmatter(pages, "完全不同的书名")["fields"] == {}


def test_english_current_edition_not_original_or_reprint():
    result = extract_frontmatter(
        [
            page(
                "Studies of Rhetoric\nISBN 12345\n"
                "Originally published in 1953\nThis edition published in 2020\nReprinted in 2022"
            )
        ],
        "Studies of Rhetoric",
    )
    assert result["fields"]["year"] == "2020"


def test_filename_cleanup_preserves_real_subtitles_and_never_guesses_authors():
    assert clean_title("语言研究_张三.pdf", attachment=True) == "语言研究"
    assert (
        clean_title(
            "语言研究 (张三编, 张三, author) (z-library.sk, 1lib.sk, z-lib.sk)",
            attachment=True,
        )
        == "语言研究"
    )
    assert clean_title("语言研究（第二版）", attachment=True) == "语言研究（第二版）"
    assert clean_title("model_name_研究", attachment=False) == "model_name_研究"
    assert (
        clean_title("语言研究（张三）", attachment=True, authors=["张三"]) == "语言研究"
    )
    assert (
        extract_frontmatter([page("1953年提出理论。2018年进一步发展。")], "语言研究")[
            "fields"
        ]
        == {}
    )


class Registry:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.execute(
                "CREATE TABLE pdf_pages(digest TEXT,config TEXT,page INTEGER,kind TEXT,native TEXT,ocr TEXT)"
            )

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def current(self, source):
        return False


def test_cached_ocr_refreshes_missing_metadata_without_mutating_source(tmp_path):
    registry = Registry(tmp_path / "sources.sqlite3")
    resolver = BibliographyResolver(registry)
    source = dict(
        sha256="v1",
        parser_version="parser",
        metadata=dict(
            title="语言研究_张三", itemType="attachment", authors=[], year=""
        ),
    )
    original = copy.deepcopy(source)
    with registry.connect() as db:
        db.execute("INSERT INTO pdf_pages VALUES('v1','parser',1,'regions','','')")
    assert not resolver.resolve(source)["year"]
    with registry.connect() as db:
        db.execute(
            "UPDATE pdf_pages SET ocr=?",
            ("语言研究\n博士学位论文\n学位申请人：张三\n2018年5月",),
        )
    fixed = resolver.resolve(source)
    assert (
        fixed["year"] == "2018"
        and fixed["authors"] == ["张三"]
        and fixed["title"] == "语言研究"
    )
    assert fixed["bibliography_provenance"]["evidence"]["year"][0]["page"] == 1
    # Persistence and different content hashes; old scopes and metadata untouched.
    assert BibliographyResolver(registry).resolve(source) == fixed
    assert not resolver.resolve(source | {"sha256": "v2"})["year"]
    assert source == original
    supplied = source | {
        "metadata": dict(title="正式题名", authors=["用户作者"], year="2021")
    }
    assert resolver.resolve(supplied) == supplied["metadata"]


def test_native_fallback_only_when_no_cached_pages_and_result_reused(tmp_path):
    resolver = BibliographyResolver(Registry(tmp_path / "sources.sqlite3"))
    source = dict(sha256="v1", metadata=dict(title="语言研究", authors=[], year=""))
    calls = []
    resolver._native_pages = lambda s: (
        calls.append(s) or [page("语言研究\n博士学位论文\n2018年5月")]
    )
    assert resolver.resolve(source)["year"] == "2018"
    assert resolver.resolve(source)["year"] == "2018"
    assert len(calls) == 1


def test_read_failure_preserves_original_metadata_and_title(tmp_path):
    resolver = BibliographyResolver(Registry(tmp_path / "sources.sqlite3"))
    resolver._native_pages = lambda s: (_ for _ in ()).throw(OSError("unavailable"))
    result = resolver.resolve(
        dict(sha256="v1", metadata=dict(title="语言研究_张三", itemType="attachment"))
    )
    assert result["title"] == "语言研究" and not result.get("year")


def test_journal_publication_year_and_multi_author_header_not_received_date():
    result = extract_frontmatter(
        [
            page("2013年第3期 某大学学报\n收稿日期:2012-12-10\n语言研究:方法和领域"),
            page("第3期 张 三，李四:语言研究:方法和领域", 2),
        ],
        "语言研究_方法和领域",
    )
    assert result["fields"] == dict(
        year="2013", authors=["张三", "李四"], title="语言研究:方法和领域"
    )


def test_cip_multiple_authors_and_translation_author_field():
    result = extract_frontmatter(
        [page("图书在版编目(CIP)数据\n语言研究/张三,李四著.某出版社,2001\nISBN 12345")],
        "语言研究",
    )
    assert result["fields"]["authors"] == ["张三", "李四"]
    result = extract_frontmatter(
        [
            page(
                "版权信息\n书名：小说理论\n作者：（美）韦恩·布斯\n译者：译者甲,译者乙\nISBN 12345"
            )
        ],
        "小说理论",
    )
    assert result["fields"]["authors"] == ["韦恩·布斯"]
    assert "year" not in result["fields"]
