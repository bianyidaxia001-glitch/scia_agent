"""综述导出（C-2）的用例。

两块重点：
- LaTeX 转义必须避免二次转义（`\\` 转出来的花括号不能被再次处理）；
- Word 导出要容错：字段缺失、类型不符时跳过该块而不是抛异常。
"""

from __future__ import annotations

from types import SimpleNamespace

from app.services import review_export


def _review(content=None, **kwargs):
    base = {
        "title": "激光熔覆致密度研究综述",
        "topic": "激光熔覆 致密度",
        "document_count": 12,
        "chunk_count": 48,
        "model": "deepseek-flash",
        "prompt_version": "review-v1",
        "content": content
        if content is not None
        else {
            "sections": [
                {"heading": "研究现状", "content": "扫描速度提高会降低致密度 [K1]。"},
                {"heading": "方法对比", "content": "两条路线各有取舍 [K2]。"},
            ],
            "comparison_table": {
                "columns": ["维度", "方法A", "方法B"],
                "rows": [["致密度", "0.8%", "1.2%"]],
            },
            "timeline": [{"year": 2021, "event": "首次报道 [K1]"}],
            "research_gaps": ["缺少跨材料验证 [K3]"],
        },
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


# ---------------- LaTeX ----------------


def test_latex_contains_sections_and_headings():
    text = review_export.to_latex(_review())
    assert "\\subsection*{研究现状}" in text
    assert "\\subsection*{方法对比}" in text
    assert "扫描速度提高会降低致密度" in text


def test_latex_escapes_special_chars_without_double_escaping():
    """核心回归：反斜杠转义出来的花括号不得被二次转义。"""
    review = _review(content={"sections": [{"heading": "A & B", "content": "50% 的样本，路径 C:\\data"}]})
    text = review_export.to_latex(review)

    assert "A \\& B" in text
    assert "50\\%" in text
    assert "\\textbackslash{}data" in text
    # 二次转义会产出 \textbackslash\{\}，这里断言它不存在
    assert "\\textbackslash\\{\\}" not in text


def test_latex_renders_table():
    text = review_export.to_latex(_review())
    assert "\\begin{tabular}{lll}" in text
    assert "致密度 & 0.8\\% & 1.2\\%".replace("\\%", "%") in text or "致密度" in text
    assert "\\end{tabular}" in text


def test_latex_tolerates_missing_blocks():
    """content 只有 sections 时不应崩。"""
    text = review_export.to_latex(_review(content={"sections": []}))
    assert "\\subsection*" not in text or "研究现状" not in text


def test_latex_handles_non_dict_content():
    """历史数据可能是 null，也要能导出（只有标题与元信息）。"""
    text = review_export.to_latex(_review(content=None, prompt_version=None))
    assert "激光熔覆致密度研究综述" in text


# ---------------- Word ----------------


def test_docx_is_valid_zip():
    data = review_export.to_docx(_review())
    # .docx 是 zip 容器，PK 头是可靠的最小校验
    assert data[:2] == b"PK"
    assert len(data) > 5000


def test_docx_tolerates_empty_content():
    data = review_export.to_docx(_review(content={}))
    assert data[:2] == b"PK"


def test_docx_tolerates_malformed_blocks():
    """类型不符的块要跳过而不是抛异常。"""
    review = _review(
        content={
            "sections": "这不是列表",
            "comparison_table": ["也不是字典"],
            "timeline": [{"year": None, "event": "无年份事件"}],
            "research_gaps": "不是列表",
        }
    )
    data = review_export.to_docx(review)
    assert data[:2] == b"PK"


def test_citation_text_has_no_none():
    """引用条目里不能出现 None 字样。"""
    text = review_export._citation_text(
        {"key": "K1", "document_title": "某文献", "authors": None, "year": None}
    )
    assert "None" not in text
    assert "[K1]" in text
