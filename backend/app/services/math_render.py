"""公式转 Word：三档降级（B4-16c）。

## 三档是什么，为什么必须是三档

期刊/导师要的是「打开 Word 能直接改公式」。而 LaTeX → Word 原生公式（OMML）
没有一个可靠的纯 Python 通路，能用的只有「MathML → XSLT → OMML」这条：

| 档 | 做法 | 结果 | 依赖 |
|---|---|---|---|
| ① `omml` | `latex2mathml` → MathML → `MML2OMML.XSL` → OMML | **Word 里可编辑** | `latex2mathml` + XSL 文件 |
| ② `png` | matplotlib 的 mathtext 渲染成 300dpi PNG 嵌入 | 不可编辑，但看得见 | `matplotlib` |
| ③ `text` | 原样写成 `$...$` | 只能照着重新录 | 无 |

**所以对外绝不能承诺「导出后公式一定可编辑」** —— 计划表原话。
真实会掉档的输入（实测）：`\\begin{aligned}` 会让 `latex2mathml` 产出非法 XML
（`&` 没转义），矩阵虽然能转但 Word 里改起来也别扭。这些都会降到 ②③。

## XSL 文件为什么不进仓库

`MML2OMML.XSL` 是 **Microsoft Office 的随附文件**（194KB，版权归微软），
随 Office / Word 安装。把它拷进仓库等于分发别人的版权文件。

所以运行时**在几个已知路径里找**，找不到就整档跳过 —— 这就是 ① 不是
「装个包就有」而是「本机有 Office 才有」的原因。要找别处的，设环境变量
`SCIA_MML2OMML_XSL` 指向文件即可。

## 为什么 PNG 档要挡掉含中文的公式

matplotlib 的 mathtext 用的是 DejaVu Sans，**没有汉字字形**，`\\text{熔池温度}`
会渲成四个方框（实测，日志里是 `Glyph 29076 missing from font(s) DejaVu Sans`）。
方框比源码还糟：用户会以为公式坏了。所以含 CJK 的公式在 ② 档直接跳过，
落到 ③ 档写源码 —— 至少他知道要去 Word 里自己录。
"""

from __future__ import annotations

import io
import logging
import os
import re
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

# 公式档位
KIND_OMML = "omml"
KIND_PNG = "png"
KIND_TEXT = "text"

# 渲染 PNG 用的分辨率。300dpi 是投稿要求的下限；
# 再高只会让 docx 变大（每个公式几十 KB），打印看不出差别
PNG_DPI = 300

# 公式的字号（pt）。与正文同号 —— 公式比正文小会显得像脚注
PNG_FONT_SIZE = 10.5

# 含这些字符就认为「公式里有中文」，PNG 档跳过（理由见模块注释）
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")


@dataclass(frozen=True)
class MathImage:
    """一张渲好的公式图。

    尺寸一并带出来：Word 里插图要按**物理尺寸**放，而不是按像素。
    300dpi 下 42px 是 10pt —— 直接按 96dpi 换算会放大三倍，一页只放得下一个公式。
    """

    data: bytes
    width_px: int
    height_px: int
    dpi: int

    @property
    def width_inch(self) -> float:
        return self.width_px / max(1, self.dpi)

    @property
    def height_inch(self) -> float:
        return self.height_px / max(1, self.dpi)


@dataclass(frozen=True)
class RenderedFormula:
    """一个公式的渲染结果。`kind` 决定 Word 里放什么。"""

    kind: str
    tex: str
    # kind == omml 时是 `<m:oMath>` 的 XML 字符串
    omml: str | None = None
    # kind == png 时是图
    image: MathImage | None = None
    # 为什么落到这一档（写进报告，也写日志）
    reason: str = ""


# ---------------------------------------------------------------------------
# ① OMML：latex2mathml + MML2OMML.XSL
# ---------------------------------------------------------------------------

_XSL_CANDIDATES = (
    # Windows：Office 2013–2024（含 365）。按新到旧
    r"C:\Program Files\Microsoft Office\root\Office16\MML2OMML.XSL",
    r"C:\Program Files (x86)\Microsoft Office\root\Office16\MML2OMML.XSL",
    r"C:\Program Files\Microsoft Office\Office16\MML2OMML.XSL",
    r"C:\Program Files (x86)\Microsoft Office\Office16\MML2OMML.XSL",
    r"C:\Program Files\Microsoft Office\root\Office15\MML2OMML.XSL",
    r"C:\Program Files\Microsoft Office\Office15\MML2OMML.XSL",
    r"C:\Program Files\Microsoft Office\Office14\MML2OMML.XSL",
    # macOS
    "/Applications/Microsoft Word.app/Contents/Resources/MML2OMML.XSL",
    "/Applications/Microsoft Office 2011/Office/MML2OMML.XSL",
)


class _XslMissing(RuntimeError):
    """找不到 MML2OMML.XSL —— ① 档整体不可用。"""


@lru_cache(maxsize=1)
def find_xsl() -> Path | None:
    """找 MML2OMML.XSL。找不到返回 None（不是异常：① 档是可选的）。

    顺序：环境变量 → 已知安装路径。环境变量优先，因为有人把 Office
    装在非标准盘（本机就是 `D:\\Program Files\\...` 那种）。
    """
    override = os.environ.get("SCIA_MML2OMML_XSL", "").strip()
    if override != "":
        path = Path(override)
        if path.is_file():
            return path
        # 设了但指错了，要说出来 —— 否则会静默掉到 ②③ 档，
        # 用户只看到「公式变成图片了」，永远猜不到是环境变量写错
        logger.warning("SCIA_MML2OMML_XSL 指向的文件不存在：%s", override)
    for candidate in _XSL_CANDIDATES:
        path = Path(candidate)
        if path.is_file():
            return path
    return None


@lru_cache(maxsize=4)
def _load_transform(xsl_path: str):
    """解析并编译 XSLT。按路径缓存 —— 194KB 的样式表每次重解析要十几毫秒。"""
    from lxml import etree

    stylesheet = etree.parse(xsl_path)
    return etree.XSLT(stylesheet)


# lxml 的 XSLT 对象**不是线程安全的**：并发 apply 会互相踩。
# FastAPI 的同步端点跑在线程池里，同一篇论文的两个导出请求完全可能同时进来。
# 一把锁足够 —— 单个公式的转换是毫秒级，而导出本来就只有几十个公式。
_omml_lock = threading.Lock()


def omml_available() -> bool:
    """① 档能不能用。`latex2mathml` 装了 + XSL 找得到。"""
    try:
        import latex2mathml.converter  # noqa: F401
    except Exception:  # pragma: no cover - 依赖缺失时才走到
        return False
    return find_xsl() is not None


def _mathml_to_omml(mathml: str) -> str:
    """MathML 字符串 → `<m:oMath>` 的 XML 字符串。失败抛异常。"""
    from lxml import etree

    xsl_path = find_xsl()
    if xsl_path is None:
        raise _XslMissing("找不到 MML2OMML.XSL")

    transform = _load_transform(str(xsl_path))
    root = etree.fromstring(mathml.encode("utf-8"))
    with _omml_lock:
        result = transform(root)

    node = result.getroot()
    if node is None:
        raise ValueError("XSLT 没有产出节点")
    tag = etree.QName(node).localname
    if tag == "oMathPara":
        # display 模式下 XSLT 会包一层 `oMathPara`（「独占一行的公式」容器）。
        # 我们不用它：Word 里公式要跟编号排在同一行（居中制表位 + 右对齐编号），
        # `oMathPara` 会自己占满整行，把编号挤到下一行去。
        inner = node.find("{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath")
        if inner is None:
            raise ValueError("oMathPara 里没有 oMath")
        node = inner
    elif tag != "oMath":
        raise ValueError(f"XSLT 产出的不是公式节点：{tag}")

    return etree.tostring(node, encoding="unicode")


def latex_to_omml(tex: str, *, display: bool = True) -> str:
    """LaTeX → OMML 片段。失败抛异常（由 `render_formula` 决定降档）。"""
    import latex2mathml.converter as converter

    mathml = converter.convert(tex, display="block" if display else "inline")
    return _mathml_to_omml(mathml)


# ---------------------------------------------------------------------------
# ② PNG：matplotlib mathtext
# ---------------------------------------------------------------------------


def png_available() -> bool:
    """② 档能不能用（matplotlib 装没装）。

    只 import 一次就缓存 —— `import matplotlib` 要 0.5 秒，
    而「文档里一个公式都没有」是常见情况。
    """
    try:
        import matplotlib.mathtext  # noqa: F401
    except Exception:  # pragma: no cover
        return False
    return True


def render_png(tex: str) -> MathImage:
    """LaTeX → PNG。失败抛异常。"""
    import warnings

    from matplotlib import mathtext
    from matplotlib.font_manager import FontProperties
    from PIL import Image

    buffer = io.BytesIO()
    with warnings.catch_warnings():
        # 缺字形时 matplotlib 会刷一串 UserWarning（含中文时每字一条），
        # 而我们已经在上层拦了 CJK，这里的警告只会是噪音
        warnings.simplefilter("ignore")
        mathtext.math_to_image(
            tex,
            buffer,
            prop=FontProperties(size=PNG_FONT_SIZE),
            dpi=PNG_DPI,
            format="png",
        )
    data = buffer.getvalue()
    if not data.startswith(b"\x89PNG"):
        raise ValueError("matplotlib 没产出 PNG")
    with Image.open(io.BytesIO(data)) as image:
        width_px, height_px = image.size
    if width_px <= 0 or height_px <= 0:
        raise ValueError("公式图尺寸为 0")
    return MathImage(data=data, width_px=width_px, height_px=height_px, dpi=PNG_DPI)


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------


def render_formula(tex: str, *, display: bool = True) -> RenderedFormula:
    """一个公式按 ①②③ 依次尝试，返回第一个成功的档。

    **不抛异常**：公式写错不该让整篇导出失败。最差也能落到 ③ 档
    （写源码），读者至少知道这里有个公式、内容是什么。
    """
    source = str(tex or "").strip()
    if source == "":
        return RenderedFormula(kind=KIND_TEXT, tex="", reason="空公式")

    # ① 可编辑优先
    if omml_available():
        try:
            return RenderedFormula(
                kind=KIND_OMML, tex=source, omml=latex_to_omml(source, display=display)
            )
        except Exception as error:  # 语法不支持、XML 非法等
            omml_reason = f"{type(error).__name__}: {error}"
            logger.debug("公式转 OMML 失败（%s），降到下一档：%s", omml_reason, source[:60])
    else:
        omml_reason = "本机没有 MML2OMML.XSL（Office 未安装）或未装 latex2mathml"

    # ② 图片（含中文的跳过：渲出来是方框，比源码还糟）
    if _CJK.search(source):
        return RenderedFormula(
            kind=KIND_TEXT,
            tex=source,
            reason=f"{omml_reason}；公式含中文，转图会成方框",
        )
    if png_available():
        try:
            return RenderedFormula(
                kind=KIND_PNG, tex=source, image=render_png(source), reason=omml_reason
            )
        except Exception as error:
            png_reason = f"{type(error).__name__}: {error}"
            logger.debug("公式转 PNG 失败（%s）：%s", png_reason, source[:60])
    else:
        png_reason = "未装 matplotlib"

    # ③ 源码
    return RenderedFormula(
        kind=KIND_TEXT,
        tex=source,
        reason=f"{omml_reason}；{png_reason}",
    )


def source_text(formula: RenderedFormula, *, display: bool) -> str:
    """③ 档写进 Word 的文本。保留定界符，读者能看出这是公式源码。"""
    return f"$${formula.tex}$$" if display else f"${formula.tex}$"


def describe_capabilities() -> dict[str, object]:
    """当前机器能到哪一档。给前端「导出前提示」与排障用。"""
    xsl = find_xsl()
    return {
        "omml": omml_available(),
        "png": png_available(),
        "xsl_path": str(xsl) if xsl is not None else "",
    }
