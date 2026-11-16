"""PDF 折行还原的单元测试（`app/services/text_fold.py`）。

## 为什么这条要单独测

折行还原被**分块**和**逐段翻译**两条链路共用，任一处写错都会同时污染
检索片段与对照译文，而且症状很隐蔽：接口 200、有内容，只是内容读不成句。
所以规则本身要有独立断言，不依赖某条高层链路「看起来还行」。
"""

from __future__ import annotations

from app.services.text_fold import is_cjk, join_wrapped, unfold_pdf_lines


def test_is_cjk_covers_chinese_and_fullwidth_punct() -> None:
    assert is_cjk("企") is True
    assert is_cjk("，") is True
    assert is_cjk("Ａ") is True  # 全角字母
    assert is_cjk("A") is False
    assert is_cjk("") is False


def test_join_wrapped_merges_english_hyphenated_word() -> None:
    """行尾连字符 + 下一行小写 → 还原成一个词，不留连字符。"""
    assert join_wrapped("information trans-", "parency") == "information transparency"


def test_join_wrapped_keeps_hyphen_when_next_line_is_capitalized() -> None:
    """「Self-」+「Report」这种是真连字符复合词，不能删。"""
    assert join_wrapped("Self-", "Report measures") == "Self- Report measures"


def test_join_wrapped_does_not_insert_space_between_cjk() -> None:
    assert join_wrapped("如何在建设现代化金融体系", "的过程中协同推进") == (
        "如何在建设现代化金融体系的过程中协同推进"
    )


def test_join_wrapped_inserts_space_between_latin_words() -> None:
    assert join_wrapped("This paper studies", "corporate fraud") == (
        "This paper studies corporate fraud"
    )


def test_unfold_pdf_lines_joins_single_newlines() -> None:
    """单个换行是排版折行，必须接回同一段。"""
    text = "守法合规经营是企业高质量发展的基本要求，\n如何在建设现代化金融体系的过程中协同推进\n企业违规行为防范和治理。"
    assert "\n" not in unfold_pdf_lines(text)
    assert unfold_pdf_lines(text) == (
        "守法合规经营是企业高质量发展的基本要求，如何在建设现代化金融体系的过程中协同推进企业违规行为防范和治理。"
    )


def test_unfold_pdf_lines_keeps_blank_line_as_paragraph_break() -> None:
    """空行才是真段边界，必须保留。"""
    text = "第一段的第一行\n第一段的第二行\n\n第二段"
    assert unfold_pdf_lines(text) == "第一段的第一行第一段的第二行\n\n第二段"


def test_unfold_pdf_lines_is_idempotent() -> None:
    """还原过的文本再跑一遍，结果不变（分块与翻译都会调用，必须幂等）。"""
    once = unfold_pdf_lines("A\nB\n\nC\nD")
    assert unfold_pdf_lines(once) == once


def test_unfold_pdf_lines_normalizes_crlf() -> None:
    assert unfold_pdf_lines("甲\r\n乙\r\n\r\n丙") == "甲乙\n\n丙"


def test_unfold_pdf_lines_handles_empty_and_blank_lines() -> None:
    assert unfold_pdf_lines("") == ""
    assert unfold_pdf_lines("\n\n\n") == ""
    assert unfold_pdf_lines("   \n  \n ") == ""


def test_unfold_pdf_lines_joins_fragmented_chinese_header() -> None:
    """复现实测症状：中文期刊 PDF 抽出来的「［/收稿日期/］/2025-12-16」。"""
    text = "［\n收稿日期\n］\n2025-12-16"
    assert unfold_pdf_lines(text) == "［收稿日期］2025-12-16"
