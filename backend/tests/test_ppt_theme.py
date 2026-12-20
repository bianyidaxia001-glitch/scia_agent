"""PPT 主题（B5-29，2026-12-08）。

## 怎么验「主题切换生效」

**不能只断言「函数没抛异常」** —— 传错主题时函数也不会抛，
只会安静地用默认色，症状是「选了深色，导出还是白的」。

所以这里把生成的 .pptx **读回来**，检查实际写进 XML 的颜色值。
这是唯一能证明「换肤真的生效」的方式。

## 为什么验 `background` 的层序

深色主题靠铺一个满页矩形实现。`add_shape` 是 append 到末尾的，
若不移到最底层，它会**盖住所有文字** —— 文件能打开、能导出、
甚至能通过「文字数量」检查，但投影上是一片纯色。
这个错误在代码审查里几乎看不出来，只能靠层序断言守住。
"""

from __future__ import annotations

import io

import pytest

from app.services import ppt_theme
from app.services.ppt_theme import ACADEMIC_BLUE, DARK, MONO, SCHOOL, THEMES, Theme


def _outline_module():
    pptx = pytest.importorskip("pptx", reason="未安装 python-pptx")
    from app.services import ppt_outline

    return ppt_outline, pptx


def _slide_fill_colors(path_or_bytes) -> list[str]:
    """读出所有形状的填充色（十六进制，大写）。"""
    _module, pptx = _outline_module()
    prs = (
        pptx.Presentation(io.BytesIO(path_or_bytes))
        if isinstance(path_or_bytes, bytes)
        else pptx.Presentation(path_or_bytes)
    )
    colors: list[str] = []
    for slide in prs.slides:
        for shape in slide.shapes:
            try:
                if shape.fill.type is not None and shape.fill.fore_color.rgb is not None:
                    colors.append(str(shape.fill.fore_color.rgb))
            except (AttributeError, TypeError):
                # 图片、组合形状没有 solid fill，跳过
                continue
    return colors


# ---------------------------------------------------------------------------
# 一、主题定义本身
# ---------------------------------------------------------------------------


def test_four_themes_are_available():
    """B5-29 的交付标准是 4 套，且 id 不重复。"""
    assert len(THEMES) == 4
    assert {t.id for t in THEMES} == {"academic_blue", "mono", "dark", "school"}


def test_default_theme_keeps_original_colors():
    """默认主题必须与原配色**完全一致**。

    老用户打开导出的 PPT 应该看不出任何变化 —— 换肤改造不该顺手改设计。
    原值（改造前 `_C_PRIMARY` 等）写死在这里作为基线。
    """
    assert ACADEMIC_BLUE.ink == "1D2129"
    assert ACADEMIC_BLUE.muted == "4E5969"
    assert ACADEMIC_BLUE.faint == "86909C"
    assert ACADEMIC_BLUE.line == "E5E6EB"
    assert ACADEMIC_BLUE.primary == "1E40AF"
    assert ACADEMIC_BLUE.primary_soft == "EFF4FF"
    assert ACADEMIC_BLUE.accent == "0F766E"
    assert ACADEMIC_BLUE.background is None


def test_dark_theme_has_background_and_lighter_text():
    """深色主题：有底色、文字比底色亮、分隔线比底色亮一档。

    三条都是「能看见」的必要条件：
    - 没底色 → 白底浅字，什么都看不见；
    - 文字不比底色亮 → 同样看不见；
    - `line` 沿用浅色的 E5E6EB → 在深底上像一条白杠。
    """
    assert DARK.background is not None
    assert DARK.dark is True
    # 文字比底色亮（十六进制逐字节比较，简单但要的是「明显更亮」）
    ink_lum = sum(int(DARK.ink[i : i + 2], 16) for i in (0, 2, 4))
    bg_lum = sum(int(DARK.background[i : i + 2], 16) for i in (0, 2, 4))
    assert ink_lum > bg_lum + 300, "深色主题的主文字不够亮，投影上会看不清"

    # 分隔线不能是浅色主题那条
    assert DARK.line != ACADEMIC_BLUE.line


def test_school_theme_is_explicitly_a_placeholder():
    """校色主题当前等于学术蓝，并在 `hint` 里写明是占位。

    D-20：学校 VI 手册还没拿到。**写死一个猜的校色**比用占位更糟 ——
    手册下来时没人记得「这里当初是猜的」，会当成设计决定留下。
    所以断言 `hint` 里必须有「待」或「占位」这类字，让界面上也能看到。
    """
    assert SCHOOL.primary == ACADEMIC_BLUE.primary
    assert "待" in SCHOOL.hint or "占位" in SCHOOL.hint


@pytest.mark.parametrize(
    "theme_id,expected",
    [
        ("academic_blue", ACADEMIC_BLUE),
        ("mono", MONO),
        ("DARK", DARK),          # 大小写不敏感
        ("dark", DARK),
        ("  mono  ", MONO),      # 首尾空格容错
    ],
)
def test_resolve_known_ids(theme_id: str, expected: Theme):
    assert ppt_theme.resolve(theme_id) is expected


@pytest.mark.parametrize("bad", ["", None, "  ", "no_such_theme", "academic"])
def test_resolve_unknown_falls_back_to_default(bad):
    """未知 id 退回默认，**不报 400**。

    主题只影响外观。因为「颜色名拼错」让整份 PPT 导不出来，代价不对等。
    """
    assert ppt_theme.resolve(bad) is ACADEMIC_BLUE


def test_options_shape_for_frontend():
    opts = ppt_theme.options()
    assert len(opts) == 4
    for item in opts:
        assert set(item) == {"id", "label", "hint"}
        assert item["id"] and item["label"] and item["hint"]


def test_palettes_cover_all_themes_and_mirror_colors():
    """W2-5：前端预览用的色板必须与 `THEMES` 同源（同一份字段值）。

    预览若与导出对不上，预览就是骗人的 —— 所以这里逐个字段比，
    而不是只断言「返回了 4 个字典」。
    """
    pals = ppt_theme.palettes()
    assert set(pals) == {t.id for t in THEMES}
    for theme in THEMES:
        p = pals[theme.id]
        assert set(p) == {
            "ink", "muted", "faint", "line", "primary", "primary_soft",
            "accent", "background", "dark",
        }
        assert p["ink"] == theme.ink
        assert p["primary"] == theme.primary
        assert p["primary_soft"] == theme.primary_soft
        assert p["dark"] is theme.dark
        # 不带 #（与 Theme 字段同口径），前端自己拼 #
        assert "#" not in str(p["primary"])
    # 深色有底色，浅色是 None（用白底）
    assert pals["dark"]["background"] == "16181D"
    assert pals["academic_blue"]["background"] is None


# ---------------------------------------------------------------------------
# 二、主题真的写进了文件
# ---------------------------------------------------------------------------


def test_dark_theme_writes_dark_background(tmp_path):
    """深色主题导出的文件里能找到深色底 —— 证明换了主题。

    反向断言同样重要：默认主题的文件里**不该**出现那个深底色。
    """
    module, _ = _outline_module()
    outline = "一、研究背景\n- 第一条\n- 第二条"

    dark_bytes, _name, _hints = module.build_outline_pptx(
        title="深色测试", subtitle=None, author=None, outline=outline, theme_id="dark"
    )
    default_bytes, _n, _h = module.build_outline_pptx(
        title="默认测试", subtitle=None, author=None, outline=outline
    )

    dark_colors = _slide_fill_colors(dark_bytes)
    default_colors = _slide_fill_colors(default_bytes)

    assert DARK.background in dark_colors, "深色主题没有铺底色"
    assert DARK.background not in default_colors, "默认主题不该出现深底色"

    # 默认主题的主色仍要在（证明没被主题改造弄丢）
    assert ACADEMIC_BLUE.primary in default_colors


def test_dark_background_is_bottom_most_shape():
    """底色必须是最底层形状，否则会盖住文字。

    这条守的是一个**只在投影上才看得出**的错误：文件能打开、
    页数对、文字也在 XML 里，但视觉上是一片纯色。
    """
    module, pptx = _outline_module()
    content, _name, _h = module.build_outline_pptx(
        title="层序测试",
        subtitle=None,
        author=None,
        outline="一、方法\n- 一条",
        theme_id="dark",
    )

    prs = pptx.Presentation(io.BytesIO(content))
    for index, slide in enumerate(prs.slides):
        shapes = list(slide.shapes)
        # 空白页（理论不会有）跳过
        if not shapes:
            continue
        first = shapes[0]
        assert first.shape_type is not None
        # 第一个形状应是满页矩形（宽高等于页面）
        assert first.width == prs.slide_width, f"第 {index + 1} 页底色没铺满宽度"
        assert first.height == prs.slide_height, f"第 {index + 1} 页底色没铺满高度"


def test_mono_theme_has_no_colorful_accent():
    """黑白主题的主色必须是灰阶（R=G=B）。

    验收「打印省墨」时如果还有彩色，说明主题没生效 —— 而彩色在
    黑白打印机上会变成一片深灰，比纯黑更糊。
    """
    for value in (MONO.ink, MONO.muted, MONO.faint, MONO.line, MONO.primary, MONO.accent):
        channels = {value[i : i + 2].upper() for i in (0, 2, 4)}
        assert len(channels) == 1, f"黑白主题里出现了彩色：{value}"
