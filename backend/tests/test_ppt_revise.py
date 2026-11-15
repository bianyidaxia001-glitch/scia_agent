"""PPT 修改服务（D7）的单元测试。

## 为什么单独一个文件

`ppt_revise.py` 是新模块，直接操作 OOXML（`sldIdLst`、theme XML），
python-pptx 对这些没有高层 API。这类代码最容易在「看起来跑通了」之后
在真实 PowerPoint 里打不开，所以每条操作都要断言**改完的文件能被重新解析**，
而不是只断言返回值。

## 测试策略

- 用 python-pptx 现场造一个 3 页 PPT 当输入，不依赖仓库里的样例文件
- 每个操作单独测 + 一个组合场景
- 错误分支（页序不是排列、颜色非法、删光所有页）必须有

"""

from __future__ import annotations

import io

import pytest

from app.services import ppt_revise


def make_pptx(titles: list[str], *, with_image: bool = False) -> bytes:
    """造一个最小 PPT：每页一个标题框 + 一个正文框。"""
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    blank = prs.slide_layouts[6]
    for text in titles:
        slide = prs.slides.add_slide(blank)
        box = slide.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(6), Inches(1))
        box.text_frame.text = text
        body = slide.shapes.add_textbox(Inches(0.5), Inches(2), Inches(6), Inches(2))
        body.text_frame.text = "正文内容"
        if with_image:
            from PIL import Image

            buf = io.BytesIO()
            Image.new("RGB", (40, 30), (30, 90, 200)).save(buf, "PNG")
            buf.seek(0)
            slide.shapes.add_picture(buf, Inches(0.5), Inches(4), Inches(1))
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def reopen(data: bytes):
    from pptx import Presentation

    return Presentation(io.BytesIO(data))


def all_text(prs) -> str:
    parts = []
    for slide in prs.slides:
        for shape in ppt_revise._iter_shapes(slide.shapes):  # noqa: SLF001
            if getattr(shape, "has_text_frame", False):
                parts.append(shape.text_frame.text)
    return "\n".join(parts)


# ---------------------------------------------------------------- inspect


def test_inspect_reads_slide_titles_and_image_flag():
    data = make_pptx(["封面", "方法", "结论"], with_image=True)
    result = ppt_revise.inspect(data)

    assert result["slide_count"] == 3
    titles = [s["title"] for s in result["slides"]]
    assert titles == ["封面", "方法", "结论"]
    # 只有每页都加了图，所以三页都应为 True
    assert all(s["has_image"] for s in result["slides"])
    assert all(s["text_chars"] > 0 for s in result["slides"])


def test_inspect_marks_missing_notes():
    data = make_pptx(["甲", "乙"])
    result = ppt_revise.inspect(data)
    assert all(s["has_notes"] is False for s in result["slides"])


def test_inspect_rejects_non_pptx():
    from app.core.errors import ApiError

    with pytest.raises(ApiError) as exc:
        ppt_revise.inspect(b"this is not a pptx at all")
    assert exc.value.code == "PPTX_UNREADABLE"


# ---------------------------------------------------------------- replace_text


def test_replace_text_hits_all_slides():
    data = make_pptx(["旧标题A", "旧标题B"])
    out, report = ppt_revise.revise(
        data, [{"kind": "replace_text", "old": "旧标题", "new": "新标题"}]
    )

    assert report["operations"][0]["hits"] == 2
    assert report["operations"][0]["ok"] is True
    text = all_text(reopen(out))
    assert "新标题A" in text and "新标题B" in text
    assert "旧标题" not in text


def test_replace_text_reports_zero_hits_when_absent():
    """没命中要如实报 0，不能假装成功 —— 否则用户以为改好了。"""
    data = make_pptx(["甲"])
    out, report = ppt_revise.revise(
        data, [{"kind": "replace_text", "old": "不存在的词", "new": "X"}]
    )
    assert report["operations"][0]["hits"] == 0
    assert report["operations"][0]["ok"] is False


def test_replace_text_handles_split_runs():
    """PowerPoint 常把一句话拆成多个 run（换字体就拆），按 run 改会漏。

    这里手动造一个两 run 的段落，验证跨 run 也能替换。
    """
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(6), Inches(1))
    tf = box.text_frame
    para = tf.paragraphs[0]
    para.add_run().text = "前半句"
    para.add_run().text = "后半句"
    buf = io.BytesIO()
    prs.save(buf)

    out, report = ppt_revise.revise(
        buf.getvalue(),
        [{"kind": "replace_text", "old": "前半句后半句", "new": "整句替换"}],
    )
    assert report["operations"][0]["hits"] == 1
    assert "整句替换" in all_text(reopen(out))


def test_replace_text_requires_old():
    from app.core.errors import ApiError

    data = make_pptx(["甲"])
    with pytest.raises(ApiError) as exc:
        ppt_revise.revise(data, [{"kind": "replace_text", "old": "", "new": "x"}])
    assert exc.value.code == "PPTX_BAD_OP"


# ---------------------------------------------------------------- delete / reorder


def test_delete_slides_removes_right_pages():
    data = make_pptx(["第一", "第二", "第三"])
    out, report = ppt_revise.revise(data, [{"kind": "delete_slides", "indices": [1]}])

    assert report["operations"][0]["removed"] == 1
    prs = reopen(out)
    assert len(prs.slides) == 2
    text = all_text(prs)
    assert "第一" in text and "第三" in text
    assert "第二" not in text


def test_delete_all_slides_is_rejected():
    """删光会让文件在 PowerPoint 里打不开，必须拦住。"""
    from app.core.errors import ApiError

    data = make_pptx(["甲", "乙"])
    with pytest.raises(ApiError) as exc:
        ppt_revise.revise(data, [{"kind": "delete_slides", "indices": [0, 1]}])
    assert exc.value.code == "PPTX_NO_SLIDE_LEFT"


def test_reorder_changes_sequence():
    data = make_pptx(["甲", "乙", "丙"])
    out, _ = ppt_revise.revise(data, [{"kind": "reorder", "order": [2, 0, 1]}])

    prs = reopen(out)
    titles = [ppt_revise._slide_title(s) for s in prs.slides]  # noqa: SLF001
    assert titles == ["丙", "甲", "乙"]


def test_reorder_rejects_non_permutation():
    from app.core.errors import ApiError

    data = make_pptx(["甲", "乙"])
    with pytest.raises(ApiError) as exc:
        ppt_revise.revise(data, [{"kind": "reorder", "order": [0, 0]}])
    assert exc.value.code == "PPTX_BAD_ORDER"


# ---------------------------------------------------------------- accent / notes


def test_set_accent_accepts_hex_and_reports_changes():
    data = make_pptx(["甲"])
    out, report = ppt_revise.revise(data, [{"kind": "set_accent", "color": "1D4ED8"}])
    op = report["operations"][0]
    assert op["ok"] is True
    assert op["color"] == "#1D4ED8"
    assert op["changed"] > 0
    # 改完必须还能被解析
    assert len(reopen(out).slides) == 1


def test_set_accent_normalises_leading_hash():
    data = make_pptx(["甲"])
    _, report = ppt_revise.revise(data, [{"kind": "set_accent", "color": "#16A34A"}])
    assert report["operations"][0]["color"] == "#16A34A"


def test_set_accent_rejects_bad_color():
    from app.core.errors import ApiError

    data = make_pptx(["甲"])
    with pytest.raises(ApiError) as exc:
        ppt_revise.revise(data, [{"kind": "set_accent", "color": "blue"}])
    assert exc.value.code == "PPTX_BAD_COLOR"


def test_set_notes_writes_speaker_notes():
    data = make_pptx(["甲", "乙"])
    out, _ = ppt_revise.revise(
        data, [{"kind": "set_notes", "index": 1, "text": "这一页讲方法"}]
    )
    prs = reopen(out)
    assert prs.slides[1].notes_slide.notes_text_frame.text == "这一页讲方法"
    # 第一页不该被写
    first = prs.slides[0].notes_slide.notes_text_frame.text
    assert first.strip() == ""


def test_set_notes_rejects_out_of_range():
    from app.core.errors import ApiError

    data = make_pptx(["甲"])
    with pytest.raises(ApiError) as exc:
        ppt_revise.revise(data, [{"kind": "set_notes", "index": 9, "text": "x"}])
    assert exc.value.code == "PPTX_BAD_INDEX"


# ---------------------------------------------------------------- 组合与边界


def test_multiple_operations_apply_in_order():
    """顺序很关键：先替换再删页，和先删再替换结果不同。"""
    data = make_pptx(["甲标题", "乙标题", "丙标题"])
    out, report = ppt_revise.revise(
        data,
        [
            {"kind": "replace_text", "old": "乙标题", "new": "改过的乙"},
            {"kind": "delete_slides", "indices": [0]},
            {"kind": "set_notes", "index": 0, "text": "现在的第一页是乙"},
        ],
    )
    assert len(report["operations"]) == 3
    prs = reopen(out)
    assert len(prs.slides) == 2
    assert "改过的乙" in all_text(prs)
    assert prs.slides[0].notes_slide.notes_text_frame.text == "现在的第一页是乙"


def test_empty_operations_rejected():
    from app.core.errors import ApiError

    data = make_pptx(["甲"])
    with pytest.raises(ApiError) as exc:
        ppt_revise.revise(data, [])
    assert exc.value.code == "PPTX_NO_OPERATION"


def test_unknown_operation_rejected():
    from app.core.errors import ApiError

    data = make_pptx(["甲"])
    with pytest.raises(ApiError) as exc:
        ppt_revise.revise(data, [{"kind": "summon_dragon"}])
    assert exc.value.code == "PPTX_UNKNOWN_OP"


def test_output_is_reparseable_and_keeps_slide_count():
    """压轴：任何合法操作组合之后，文件都必须能被重新打开。"""
    data = make_pptx(["一", "二", "三", "四"])
    out, report = ppt_revise.revise(
        data,
        [
            {"kind": "set_accent", "color": "DC2626"},
            {"kind": "replace_text", "old": "二", "new": "两"},
            {"kind": "reorder", "order": [3, 2, 1, 0]},
            {"kind": "set_notes", "index": 0, "text": "备注"},
        ],
    )
    prs = reopen(out)
    assert len(prs.slides) == 4
    assert report["slide_count"] == 4
