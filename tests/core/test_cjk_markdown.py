from thesis_research.workspace import markdown


def test_cjk_punctuation_bold_next_to_text():
    assert "<strong>层次意识。</strong>作者" in markdown.render(
        "**层次意识。**作者提出方法。"
    )
    assert "<strong>其一，</strong>几乎" in markdown.render("**其一，**几乎所有文本。")
    assert (
        "<strong>普通粗体</strong>与<strong>层次意识。</strong>作者"
        in markdown.render("**普通粗体**与**层次意识。**作者")
    )


def test_cjk_bold_keeps_code_escaping_and_english_rules():
    assert "<code>**层次意识。**作者</code>" in markdown.render("`**层次意识。**作者`")
    assert "<script>" not in markdown.render("**<script>层次意识。</script>。**作者")
    assert "**层次意识。**作者" in markdown.render("\\*\\*层次意识。\\*\\*作者")
    assert "**Hello.**world" in markdown.render("**Hello.**world")
    assert "<strong>" not in markdown.render("**尚未完成。作者")
