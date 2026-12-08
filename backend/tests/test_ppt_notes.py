"""PPT 讲稿备注（B5-31，2026-12-08）。

## 这个文件的重心

大部分用例在测**校验**而不是「讲稿写得好不好」。理由：

讲稿写得不顺，用户自己会改；讲稿里出现一个正文没有的数字，
用户会**照着念出来** —— 在答辩现场说一个编造的数据，代价远大于排版问题。

所以「拦住新数字」是这条任务的实质，其余是配套。
"""
from __future__ import annotations

import io

import pytest

from app.services import ppt_notes
from app.services.ppt_outline import Section


# ---------------------------------------------------------------------------
# 一、数字提取与归一化
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("孔隙率 12.7%", {"12.7"}),
        ("抗拉强度 1180 MPa", {"1180"}),
        ("1,180 与 1180 是同一个数", {"1180"}),
        ("12.70 与 12.7 是同一个数", {"12.7"}),
        ("负号 -5.2 要保留", {"-5.2"}),
        ("全角１２．７也要认", {"12.7"}),
        ("没有数字的一句话", set()),
        ("", set()),
    ],
)
def test_extract_numbers_normalizes(text: str, expected: set[str]):
    """提取 + 归一化。

    `1,180`/`1180`、`12.70`/`12.7`、全角/半角 —— 三对写法必须视为同一个数字。
    不归一化会让它们互相判成「新数字」，误报一多这条校验就没人看了。
    """
    assert ppt_notes.extract_numbers(text) == expected


# ---------------------------------------------------------------------------
# 二、拦住新数字（核心）
# ---------------------------------------------------------------------------


def test_new_number_is_detected():
    """讲稿里出现正文没有的数字 → 被揪出来。"""
    allowed = ppt_notes.extract_numbers("孔隙率 12.7%，抗拉强度 1180 MPa")
    draft = "首先，孔隙率是 12.7%；其次，强度达到 1180 MPa。"

    assert ppt_notes.find_new_numbers(draft, allowed) == []

    # 加一个正文没有的数
    bad = draft + "这比对照组高出 23.5%。"
    assert ppt_notes.find_new_numbers(bad, allowed) == ["23.5"]


def test_numbers_in_different_notation_are_not_new():
    """换个写法不算新数字（`12.70` vs `12.7`、`1,180` vs `1180`）。"""
    allowed = ppt_notes.extract_numbers("孔隙率 12.7，产量 1,180")
    draft = "孔隙率 12.70，产量 1180 件。"

    assert ppt_notes.find_new_numbers(draft, allowed) == []


def test_offenders_are_ordered_and_deduped():
    """多个越界数字按出现顺序返回，且不重复。

    按顺序返回是为了让用户能顺着讲稿往下找；
    重复返回会把同一条错误刷三遍。
    """
    allowed = {"1"}
    draft = "先是 8.5，然后 9.2，又来一次 8.5。"
    assert ppt_notes.find_new_numbers(draft, allowed) == ["8.5", "9.2"]


def test_section_number_is_allowed():
    """讲稿里说「第 3 节」不算新数字 —— 节序号来自结构，不是数据。

    不允许的话，凡是「共 N 节」的讲稿都会被拦，
    而那是每页开头都会说的一句话。
    """
    sections = [
        Section(title="背景", bullets=["一条"]),
        Section(title="方法", bullets=["两条"]),
        Section(title="结果", bullets=["三条"]),
    ]
    allowed = ppt_notes.allowed_numbers_from(sections)
    note = ppt_notes.build_section_note("结果", ["三条"], index=3, total=3)
    assert ppt_notes.find_new_numbers(note, allowed) == []


# ---------------------------------------------------------------------------
# 三、讲稿拼装
# ---------------------------------------------------------------------------


def test_section_note_lists_all_bullets():
    """每一条要点都要出现在讲稿里 —— 漏一条演讲者就漏讲一点。"""
    bullets = ["激光功率 200 W", "扫描速度 800 mm/s", "层厚 30 微米"]
    note = ppt_notes.build_section_note("实验参数", bullets, index=1, total=2)

    for bullet in bullets:
        assert bullet in note
    assert "（第 1 节，共 2 节）" in note
    assert "实验参数" in note


def test_section_note_adds_connectors():
    """条目之间要有连接词，不能是「。…。…。」的清单腔。"""
    note = ppt_notes.build_section_note(
        "方法", ["先做 A", "再做 B", "最后做 C"], index=1, total=1
    )
    assert "首先" in note
    assert "其次" in note or "然后" in note


def test_single_bullet_note_has_no_connector():
    """只有一条时不用「首先」—— 一句话加连接词反而怪。"""
    note = ppt_notes.build_section_note("结论", ["只有一条结论"], index=1, total=1)
    assert "首先" not in note
    assert "只有一条结论" in note


def test_note_does_not_invent_content():
    """讲稿不得引入原文没有的**数字**或**评价性结论**。

    ## 为什么查这两样，而不是查「所有中文词」

    第一版我试图断言「每个 ≥2 字的中文片段都能在原文找到」——
    但模板句本身含变量（「这一页讲**参数**」里的「这一页讲」是固定的、
    「参数」来自原文），逐词比对必然误报。

    真正会出事的只有两类：
      ① **数字** —— 听众会把数字当事实记下来（「降低 23.5%」）；
      ② **评价性结论** —— 「显著提升」「明显优于」这类，原文没做统计检验，
         讲稿里说出来就是替作者下结论。
    其余（连接词、结构说明）不影响事实性。
    """
    bullets = ["激光功率 200 W", "扫描速度 800 mm/s"]
    note = ppt_notes.build_section_note("参数", bullets, index=1, total=1)

    # ① 数字必须全部来自原文
    source_numbers = ppt_notes.extract_numbers(" ".join(bullets) + " 参数 1")
    assert ppt_notes.find_new_numbers(note, source_numbers) == []

    # ② 不得出现评价性词汇（原文没有做统计检验，讲稿不能替作者下结论）
    forbidden = ["显著", "明显", "大幅", "优于", "领先", "突破"]
    for word in forbidden:
        assert word not in note, f"讲稿里出现了原文没有的评价性结论：{word}"


def test_cover_note_mentions_author_and_title():
    note = ppt_notes.build_cover_note("增材制造研究", ["背景", "方法"], "张三")
    assert "张三" in note
    assert "增材制造研究" in note
    assert "背景" in note


# ---------------------------------------------------------------------------
# 四、写进文件
# ---------------------------------------------------------------------------


def _outline_module():
    pptx = pytest.importorskip("pptx", reason="未安装 python-pptx")
    from app.services import ppt_outline

    return ppt_outline, pptx


def test_notes_are_written_into_pptx():
    """备注真的写进了 `notes_slide`（演讲者视图能看到）。"""
    module, pptx = _outline_module()

    content, _name, _hints = module.build_outline_pptx(
        title="备注测试",
        subtitle=None,
        author="李四",
        outline="# 背景\n- 背景要点\n\n# 方法\n- 方法要点",
    )

    prs = pptx.Presentation(io.BytesIO(content))
    slides = list(prs.slides)
    assert len(slides) >= 3

    # 封面有备注，且含作者
    assert "李四" in slides[0].notes_slide.notes_text_frame.text
    # 正文页有备注，且含该页条目
    assert "背景要点" in slides[1].notes_slide.notes_text_frame.text


def test_page_with_new_number_gets_no_note():
    """含新数字的那一页不写备注，且给出说明。

    ## 为什么不写「写了但提示一下」

    用户不会去看导出后的提示。他上台直接按演讲者视图念 ——
    那个数字就从他嘴里说出来了。宁可不给备注。
    """
    module, pptx = _outline_module()

    # 手工构造一份 notes（模拟「模型生成」的越界内容），
    # 直接测 attach_notes 的拦截行为
    prs = pptx.Presentation()
    prs.slides.add_slide(prs.slide_layouts[6])
    prs.slides.add_slide(prs.slide_layouts[6])

    from app.services.ppt_notes import attach_notes

    notes = {
        0: "封面讲稿，没有数字",
        1: "这一页说孔隙率降低了 23.5%",   # 23.5 不在允许集
    }
    warnings = attach_notes(prs, notes, allowed_numbers={"1"})

    assert len(warnings) == 1
    assert "第 2 页" in warnings[0]
    assert "23.5" in warnings[0]

    # 越界的页不写，合规的页照写
    slides = list(prs.slides)
    assert slides[1].notes_slide.notes_text_frame.text == ""
    assert slides[0].notes_slide.notes_text_frame.text == "封面讲稿，没有数字"


def test_one_bad_page_does_not_wipe_all_notes():
    """只有出问题的那一页跳过，其余页的备注保留。

    整份作废的话，用户会以为「备注功能坏了」而不是「有一页有问题」。
    """
    module, pptx = _outline_module()
    prs = pptx.Presentation()
    for _ in range(3):
        prs.slides.add_slide(prs.slide_layouts[6])

    from app.services.ppt_notes import attach_notes

    notes = {0: "第一页", 1: "第二页有 99.9", 2: "第三页"}
    warnings = attach_notes(prs, notes, allowed_numbers={"1", "2", "3"})

    slides = list(prs.slides)
    assert slides[0].notes_slide.notes_text_frame.text == "第一页"
    assert slides[1].notes_slide.notes_text_frame.text == ""
    assert slides[2].notes_slide.notes_text_frame.text == "第三页"
    assert len(warnings) == 1


def test_end_to_end_notes_have_no_new_numbers():
    """端到端：真实大纲生成的 PPT，所有备注都不含正文之外的数字。

    这是 B5-31 的交付标准「备注区有讲稿；校验拦住新数字」的整体验证。
    """
    module, pptx = _outline_module()

    outline = (
        "# 实验参数\n- 激光功率 200 W\n- 扫描速度 800 mm/s\n"
        "# 结果\n- 致密度 99.2%\n"
    )
    content, _n, hints = module.build_outline_pptx(
        title="端到端", subtitle=None, author=None, outline=outline
    )

    prs = pptx.Presentation(io.BytesIO(content))
    allowed = ppt_notes.extract_numbers(outline)
    for number in range(1, 10):
        allowed.add(str(number))

    for index, slide in enumerate(prs.slides):
        text = slide.notes_slide.notes_text_frame.text
        if not text:
            continue
        offenders = ppt_notes.find_new_numbers(text, allowed)
        assert offenders == [], f"第 {index + 1} 页备注含正文没有的数字：{offenders}"

    # 不该有越界提示
    assert not any("讲稿" in h for h in hints)
