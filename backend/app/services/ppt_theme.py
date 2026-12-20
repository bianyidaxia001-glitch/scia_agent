"""PPT 主题（B5-29，2026-12-08）。

## 为什么把颜色从常量改成 dataclass

原来是 7 个模块级常量（`_C_INK` / `_C_PRIMARY` / …），被 `achievement.py`
与 `ppt_outline.py` 共 60 处引用。加一套主题时，光「换颜色」这一个需求
就要么改 60 处、要么在每处写 `if theme == ...`。

改成 `Theme` 之后，渲染函数只认参数名（`theme.ink` / `theme.primary`），
换肤就是换一个对象。

## 四套主题的取向

| id | 用在哪 | 关键取舍 |
|---|---|---|
| `academic_blue` | 默认，组会/答辩通用 | 与原配色**完全一致**（1E40AF），老用户打开看到的东西没变 |
| `mono` | 打印、需要省墨 | 纯黑白灰，**不用纯黑**（000000 在投影上会糊成一团，用 1D2129） |
| `dark` | 暗室汇报 | 深底浅字。注意：`primary_soft` 在深底上要**比底色更亮**，否则看不到 |
| `school` | 校色 | **占位**：学校 VI 手册还没拿到（D-20），当前等于 `academic_blue` 换个名字 |

## 校色为什么是占位而不是猜一个

猜一个「内蒙古工业大学蓝」写死在代码里，等 VI 手册下来必然要改，
而改的时候没人会记得「这里当初是猜的」—— 会当成设计决定保留下来。
所以 `school` 现在的值就是学术蓝，并在注释与界面提示里都写明「待校方 VI」。

## 深色主题为什么需要单独一套 `line`

深底上 `line` 用作分隔线。若沿用浅色的 `E5E6EB`，在深底上会亮得刺眼
（对比度过高），看起来像「一条白杠」而不是分隔。深色主题的 `line`
取比底色略亮一档，只做「暗示这里有分界」。

## 前端约束

网页端有「不新增主色」的硬约束（`docs/design-v2.md`），但**PPT 不受它约束**：
PPT 是导出物，脱离网页界面存在，答辩投屏时深色主题是刚需。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Theme:
    """一套 PPT 配色。

    字段都用十六进制字符串（不带 `#`）：`python-pptx` 的
    `RGBColor.from_string` 要求这种格式，带 `#` 会抛异常。
    """

    #: 主题标识（与前端传的值一致）
    id: str
    #: 给人看的名字
    label: str
    #: 一句话说明（前端下拉里显示）
    hint: str

    #: 主文字
    ink: str
    #: 次要文字
    muted: str
    #: 更淡（页脚、单位）
    faint: str
    #: 分隔线
    line: str
    #: 主色（色带、序号、强调条）
    primary: str
    #: 主色浅底（指标卡背景）
    primary_soft: str
    #: 数据强调色
    accent: str
    #: 页面底色。`None` 表示用 PPT 默认（白）
    background: str | None = None
    #: 底色是深色时需要反转「深/浅」的语义（如封面副标题要更亮而不是更暗）
    dark: bool = False

    def hex_of(self, name: str) -> str:
        """按字段名取色（给「配置里写字符串」的场景用）。"""
        return getattr(self, name)


ACADEMIC_BLUE = Theme(
    id="academic_blue",
    label="学术蓝",
    hint="默认配色，与原组会 PPT 一致",
    ink="1D2129",
    muted="4E5969",
    faint="86909C",
    line="E5E6EB",
    primary="1E40AF",
    primary_soft="EFF4FF",
    accent="0F766E",
    background=None,
    dark=False,
)

MONO = Theme(
    id="mono",
    label="黑白",
    hint="打印省墨，适合纸质分发的材料",
    # ## 真灰阶（R=G=B），不用带色调的灰
    #
    # 一开始用了 `1D2129` / `374151` 这类「带冷调的深灰」（它们在屏幕上
    # 看着更高级）。但黑白主题的实际用途是**打印**：带色调的灰在黑白打印机上
    # 会转成不纯的中间调，看起来比纯灰更脏；三色墨盒打印时还会偏色。
    #
    # 也不用纯黑 `000000`：投影/激光打印时纯黑会糊成一块，认不出笔画。
    ink="1F1F1F",
    muted="4D4D4D",
    faint="9C9C9C",
    line="E5E5E5",
    primary="3D3D3D",
    # 浅底用很淡的灰：黑白主题里「有色块」本身就是噪音
    primary_soft="F3F3F3",
    accent="1A1A1A",
    background=None,
    dark=False,
)

DARK = Theme(
    id="dark",
    label="深色",
    hint="暗室投影，长时间看不刺眼",
    ink="F2F3F5",
    muted="C9CDD4",
    faint="86909C",
    line="3A3F47",
    primary="7BA0F7",
    # 深底上的「浅色块」必须是比底色更亮的一档，否则看不见
    primary_soft="262B33",
    accent="5EC8B0",
    background="16181D",
    dark=True,
)

#: 校色占位（D-20）。学校 VI 手册到手后替换这四行即可，其余代码不用动。
SCHOOL = Theme(
    id="school",
    label="校色",
    hint="内蒙古工业大学 VI 配色（待手册确认，当前为占位）",
    ink="1D2129",
    muted="4E5969",
    faint="86909C",
    line="E5E6EB",
    primary="1E40AF",
    primary_soft="EFF4FF",
    accent="0F766E",
    background=None,
    dark=False,
)


#: 全部可选主题。顺序即前端下拉顺序，第一个是默认。
THEMES: tuple[Theme, ...] = (ACADEMIC_BLUE, MONO, DARK, SCHOOL)

#: 默认主题 id
DEFAULT_THEME_ID = ACADEMIC_BLUE.id


def resolve(theme_id: str | None) -> Theme:
    """按 id 取主题。

    ## 未知 id 为什么退回默认而不是报 400

    主题只影响外观，不影响内容。用户传了个拼错的 id（老前端、
    或手改请求）时，退成默认能让他拿到一份可用的 PPT；
    报 400 等于「因为选错了颜色，什么都不给你」。

    接口层会把这个 id 写进审计，需要排查时能查到。
    """
    wanted = (theme_id or "").strip().lower()
    if wanted == "":
        return ACADEMIC_BLUE
    for theme in THEMES:
        if theme.id == wanted:
            return theme
    return ACADEMIC_BLUE


def options() -> list[dict[str, str]]:
    """给前端的主题清单（`id` / `label` / `hint`）。"""
    return [{"id": t.id, "label": t.label, "hint": t.hint} for t in THEMES]


def palettes() -> dict[str, dict[str, object]]:
    """每套主题的色板（W2-5，2026-12-20）—— 给前端「PPT 预览」用。

    ## 为什么不写在前端

    四套主题的色值只在 `THEMES` 里定义一次。前端若抄一份，改后端时必然
    忘同步 —— 症状是「预览是蓝的、导出来是黑的」，而预览的全部价值就是
    「导出来长这样」。所以随 `/ppt/options` 一起下发，前端只负责套样式。

    ## 字段口径

    与 `Theme` 字段一一对应，十六进制**不带 `#`**（与导出写法一致）。
    `background` 为 `None` 表示用白底 —— 原样给 `None`，前端自己回落。
    """
    out: dict[str, dict[str, object]] = {}
    for theme in THEMES:
        out[theme.id] = {
            "ink": theme.ink,
            "muted": theme.muted,
            "faint": theme.faint,
            "line": theme.line,
            "primary": theme.primary,
            "primary_soft": theme.primary_soft,
            "accent": theme.accent,
            "background": theme.background,
            "dark": theme.dark,
        }
    return out
