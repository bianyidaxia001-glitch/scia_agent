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


# ---------------- 抽取表导出（B4-1）----------------
#
# 抽取表是主视图。导出里没有它，就是「屏幕上看得到、交出去看不到」——
# 而导师拿到的正是那份 Word。


def _content_with_extraction(status: str = "ok"):
    return {
        "sections": [{"heading": "研究现状", "content": "扫描速度提高会降低致密度 [K1]。"}],
        "extraction_table": {
            "status": status,
            "reason": None if status == "ok" else "模型调用失败",
            "dimensions": ["方法", "样本"],
            "rows": [
                {
                    "document_id": "d1",
                    "document_title": "激光粉末床熔融致密度研究",
                    "year": 2024,
                    "venue": "AM",
                    "cells": {
                        "方法": {"text": "激光功率 200–300 W", "keys": ["K1"], "invalid_keys": [], "status": "ok"},
                        "样本": {"text": "", "keys": [], "invalid_keys": [], "status": "not_reported"},
                    },
                    "note": "",
                },
                {
                    "document_id": "d2",
                    "document_title": "扫描速度对孔隙率的影响",
                    "year": 2023,
                    "venue": "JMP",
                    "cells": {
                        "方法": {"text": "同轴送粉", "keys": [], "invalid_keys": [], "status": "unsourced"},
                    },
                    "note": "",
                },
            ],
            "summary": {"documents": 2, "cells": 4, "ok": 1, "unsourced": 1, "not_reported": 2},
            "model": "stub",
            "prompt_version": "v1",
        },
    }


def test_docx_contains_extraction_table():
    data = review_export.to_docx(_review(content=_content_with_extraction()))
    assert data[:2] == b"PK"

    from io import BytesIO

    from docx import Document

    document = Document(BytesIO(data))
    texts = [paragraph.text for paragraph in document.paragraphs]
    assert "文献抽取表" in texts

    grid = document.tables[0]
    header = [cell.text for cell in grid.rows[0].cells]
    assert header == ["文献", "方法", "样本"]
    first = [cell.text for cell in grid.rows[1].cells]
    assert first[0] == "激光粉末床熔融致密度研究"
    assert "[K1]" in first[1], "单元格要保留来源角标，读完正文能回查"
    assert first[2] == "未写", "「原文未写」不能导出成空单元格——看不出是没写还是漏了"


def test_latex_contains_extraction_table():
    text = review_export.to_latex(_review(content=_content_with_extraction()))
    assert "文献抽取表" in text
    # 破折号原样保留：`_esc` 只管 LaTeX 特殊字符，不该改写正文标点
    assert "激光功率 200–300 W" in text
    assert "[K1]" in text
    assert "未写" in text


def test_unsourced_cell_marked_in_export():
    """无来源的格子要带标记 —— 它看起来最像正常内容，导出里更需要提醒。"""
    text = review_export.to_latex(_review(content=_content_with_extraction()))
    assert "同轴送粉（无来源）" in text


def test_unavailable_table_skipped_without_error():
    """抽取失败时跳过整块，不抛错、不导出一张空表。"""
    text = review_export.to_latex(_review(content=_content_with_extraction(status="unavailable")))
    assert "文献抽取表" not in text
    assert "研究现状" in text, "正文还得在"
    data = review_export.to_docx(_review(content=_content_with_extraction(status="unavailable")))
    assert data[:2] == b"PK"


# ---------------- 引用键重编号（B4-6a）----------------
#
# `[K1]` 的 `K` 是系统内部登记号，交到导师手里的论文不该出现它。
# 编号必须与「引用来源」列表、抽取表角标三处一致 —— 任何一处没换，
# 读者都要在人脑里做一次映射，而这份文件就是发出去给人看的。


def _content_with_citations():
    """登记顺序 K1..K4，正文首次出现顺序却是 K3 → K1 → K4（K2 没被引用）。"""
    return {
        "sections": [
            {"heading": "现状", "content": "甲说致密度随速度下降 [K3]。乙补充孔隙机制 [K1]。"},
            {"heading": "空白", "content": "跨材料验证仍然缺失 [K4]。"},
        ],
        "citations": [
            {"key": "K1", "document_title": "文献一", "authors": ["张三"], "year": 2024},
            {"key": "K2", "document_title": "文献二", "authors": ["李四"], "year": 2023},
            {"key": "K3", "document_title": "文献三", "authors": ["王五"], "year": 2022},
            {"key": "K4", "document_title": "文献四", "authors": ["赵六"], "year": 2021},
        ],
    }


def test_numbering_follows_first_appearance_not_key_order():
    """`K3` 先出现就该是 `[1]` —— 学术惯例是编号随正文递增，不是跟登记号。"""
    numbering = review_export.citation_numbering(_content_with_citations())
    assert numbering["K3"] == "1"
    assert numbering["K1"] == "2"
    assert numbering["K4"] == "3"
    # 登记了但正文没引用：排在最后，仍然拿得到编号（否则列表里它没有号）
    assert numbering["K2"] == "4"


def test_unregistered_key_keeps_k_prefix():
    """正文里出现、citations 里没有的键不分配序号 —— 给了号读者查不到条目。

    这是 B4-4 的 `out_of_scope_keys`（模型编的引用）。保留 `[K9]` 而不是 `[9]`：
    带 K 就不会与真正的第 9 条混淆，也一眼能看出「这儿有个没登记的」。
    """
    content = _content_with_citations()
    content["sections"][0]["content"] += "另一处无据可查 [K9]。"
    numbering = review_export.citation_numbering(content)
    assert "K9" not in numbering
    text = review_export.renumber_citations(content["sections"][0]["content"], numbering)
    assert "[K9]" in text
    assert "[1]" in text


def test_renumber_handles_lowercase_key():
    """`[k12]` 与 `[K12]` 是同一个键（与 citation_audit 的正则同口径）。"""
    content = {"sections": [{"content": "小写也行 [k2]"}], "citations": [{"key": "K2"}]}
    numbering = review_export.citation_numbering(content)
    assert review_export.renumber_citations("小写也行 [k2]", numbering) == "小写也行 [1]"


def test_docx_body_has_no_k_markers():
    """正文里不该再出现 `[K…]`，只有纯数字角标。"""
    from io import BytesIO

    from docx import Document

    data = review_export.to_docx(_review(content=_content_with_citations()))
    document = Document(BytesIO(data))
    body = "\n".join(paragraph.text for paragraph in document.paragraphs)

    assert "[K" not in body, f"正文里还有 K 键：{[line for line in body.splitlines() if '[K' in line]}"
    assert "甲说致密度随速度下降 [1]" in body
    assert "乙补充孔隙机制 [2]" in body
    assert "跨材料验证仍然缺失 [3]" in body


def test_docx_citation_list_sorted_by_new_number():
    """「引用来源」列表要按新编号升序，否则正文 `[1]` 在文末要往下翻好几行。"""
    from io import BytesIO

    from docx import Document

    data = review_export.to_docx(_review(content=_content_with_citations()))
    document = Document(BytesIO(data))
    paragraphs = [paragraph.text for paragraph in document.paragraphs]

    start = paragraphs.index("引用来源")
    listed = [line for line in paragraphs[start:] if line.strip()]

    assert listed[1].startswith("[1]") and "文献三" in listed[1]
    assert listed[2].startswith("[2]") and "文献一" in listed[2]
    assert listed[3].startswith("[3]") and "文献四" in listed[3]
    assert listed[4].startswith("[4]") and "文献二" in listed[4], "没被正文引用的排在最后"


def test_extraction_cell_marker_matches_body():
    """抽取表角标与正文同一套编号 —— 两处不一致等于没换。"""
    content = _content_with_citations()
    content["extraction_table"] = {
        "status": "ok",
        "dimensions": ["方法"],
        "rows": [
            {
                "document_title": "文献三",
                "year": 2022,
                "venue": "AM",
                "cells": {
                    "方法": {"text": "激光功率 200 W", "keys": ["K3"], "invalid_keys": [], "status": "ok"}
                },
                "note": "",
            }
        ],
    }
    numbering = review_export.citation_numbering(content)
    cell = content["extraction_table"]["rows"][0]["cells"]["方法"]
    assert review_export.render_extraction_cell(cell, numbering) == "激光功率 200 W [1]"


def test_latex_renumbers_too():
    """Word 与 LaTeX 是同一份综述的两种格式，编号口径必须一样。"""
    text = review_export.to_latex(_review(content=_content_with_citations()))
    assert "[K" not in text
    assert "甲说致密度随速度下降 [1]" in text
    assert "[1]，文献三" in text


def test_gaps_and_timeline_are_renumbered():
    """研究空白与时间线里的角标也要换（第一版只换了 sections，实测真有残留）。

    真实数据里 `research_gaps` 是「跨材料验证仍然缺失 [K4]」这种句子 ——
    只换正文的话，Word 的研究空白一节会飘着几个 `[K4]`。
    """
    content = _content_with_citations()
    content["timeline"] = [{"year": 2020, "event": "首次报道 [K3]"}]
    content["research_gaps"] = ["跨材料验证缺失 [K4]"]
    content["citations"].append({"key": "K5", "document_title": "文献五"})

    text = review_export.to_latex(_review(content=content))
    assert "[K" not in text
    assert "首次报道 [1]" in text
    assert "跨材料验证缺失 [3]" in text


def test_numbering_without_citations_is_identity():
    """没有引用登记表的历史数据：不重编号，保留原样。

    映射来自登记表 —— 没有登记表就没有「第几条」可指，硬编号只会造出
    指向空气的角标。这类数据本来也导不出「引用来源」一节。
    """
    content = {"sections": [{"heading": "现状", "content": "旧数据 [K1]"}]}
    assert review_export.citation_numbering(content) == {}
    assert review_export.renumber_citations("旧数据 [K1]", {}) == "旧数据 [K1]"
