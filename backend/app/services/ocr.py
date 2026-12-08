"""扫描版 PDF 的文字识别（B3-29，2026-12-08）。

## 为什么不复用 `extract_pdf_text`

`metadata/pdf.py:extract_pdf_text` 走 pypdf 的文本层。扫描版 PDF 的**每一页
都是一张图**，文本层是空的 —— 不是抽得不好，是压根没有。这时只能把页面
**渲染成位图**再交给 OCR 引擎。

## 为什么是可选依赖

`rapidocr-onnxruntime` 装完约 120MB（含 PaddleOCR 的检测/识别/方向模型）。
这个项目的部署机是实验室的 Windows 台式机，演示前临时装依赖是常态 ——
但「装不上就不能用文献库」是不可接受的。

所以：
- **模块级不 import 它**，只在 `recognize_pdf` 里按需引入；
- 引入失败返回 `OcrUnavailable`，调用方转成 503 + 安装指引；
- 上传、检索、阅读等主流程**完全不依赖**这个模块能不能用。

## 为什么不做版面还原

真实的学术 PDF 有双栏、表格、图注、页眉页脚。做版面分析要上
`layoutparser` / PP-Structure 一整套，而且对双栏的串行错误率不比朴素方案低多少。

这里的目标是「让这篇文献能被搜到」，不是「还原出可读的 PDF」。
所以**按阅读顺序输出纯文本**，接受这些已知缺陷：
- 双栏可能左右串行
- 表格会被读成一行一行的字
- 页眉页脚混进正文

这些缺陷写进 API 的返回说明里（`warnings`），让用户知道搜出来的段落为什么怪。

## 页码从 1 开始

`page` 字段给人看（「第 7 页识别失败」）。数学上从 0 更方便，但报错信息里
写「第 6 页」会让用户翻错一页 —— 这类偏移错误排查起来极费时间。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

#: 渲染 DPI。200 是 OCR 的经验下限 ——
#: 150 时小五号字（9pt）的笔画开始粘连、识别率明显下降；
#: 300 能再提升几个点，但渲染时间和内存翻倍，对「能搜到就行」不值。
#: 实测一台普通笔记本：200 DPI 下 A4 单页约 0.6–1.2 秒（含识别）。
RENDER_DPI = 200

#: 单次识别最多处理多少页。
#:
#: 一篇 200 页的学位论文在 200 DPI 下要跑 3–4 分钟，而接口是同步的 ——
#: 不设上限会让请求超时（uvicorn 默认 60 秒），用户看到的是「失败」，
#: 但后台可能已经把前 50 页的分块写进去了，状态自相矛盾。
#:
#: 上限之外的处理方式：**只识别前 N 页并明确告知**
#: （`truncated=True` + `remaining_pages`），而不是静默截断。
#: 用户可以选择分批，或接受「只有前 60 页可检索」。
MAX_OCR_PAGES = 60

#: 判定「这一页是不是空的」的阈值。
#:
#: OCR 引擎对纯白图也会吐几个噪声字符（`|`、`.`、`—`）。把这些当正文
#: 会让分块里全是垃圾、搜索结果看着像乱码。低于这个字符数就丢弃该页。
#: 20 是经验值：一行真实文本通常 ≥ 15 字，纯噪声不超过 5 字。
MIN_PAGE_CHARS = 20


class OcrUnavailable(RuntimeError):
    """OCR 引擎没装（或装坏了）。调用方应转成 503 + 安装指引。

    单独一个异常类型而不是 `ImportError`：调用方需要区分
    「引擎不可用」（可修，给指引）和「这篇 PDF 有问题」（换文件才行）。
    """


@dataclass
class OcrResult:
    """识别结果。

    `text` 是**所有成功页按顺序拼接**的全文，直接喂给 `chunking.build_chunks`。
    `pages_ok` / `pages_failed` 记明细 —— 部分页失败时仍然要能用
    （第 3 页是整页插图、OCR 认不出来，不该让整篇识别作废）。
    """

    text: str
    pages_total: int
    pages_ok: int
    pages_failed: list[int] = field(default_factory=list)
    #: 是否因为 `MAX_OCR_PAGES` 截断了
    truncated: bool = False
    #: 截断时还剩多少页没处理
    remaining_pages: int = 0
    #: 给用户看的已知限制（双栏串行、表格失真等）
    warnings: list[str] = field(default_factory=list)


def is_available() -> bool:
    """OCR 引擎是否可用（不抛异常，供健康检查 / 界面按钮显隐用）。

    用 `importlib.util.find_spec` 而不是 try-import：
    后者会把整个 onnxruntime 加载进内存（几十 MB），
    而这个函数会在「渲染列表、判断按钮显不显示」时被频繁调用。
    """
    import importlib.util

    try:
        return importlib.util.find_spec("rapidocr_onnxruntime") is not None
    except (ImportError, ValueError):
        # `ValueError`：模块名在某些损坏的安装下会让 find_spec 抛这个
        return False


def _load_engine():
    """惰性加载 OCR 引擎（首次调用会初始化 ONNX 会话，约 1–2 秒）。"""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception as exc:  # noqa: BLE001 - 安装损坏时可能是任意异常
        raise OcrUnavailable(
            "OCR 引擎 rapidocr-onnxruntime 不可用。"
            "安装：pip install rapidocr-onnxruntime（约 120MB，含模型）"
        ) from exc

    # 模块级缓存：一次请求只初始化一次；跨请求保留也不合适（内存常驻）
    return RapidOCR()


def recognize_pdf(path: Path, *, max_pages: int | None = None) -> OcrResult:
    """把扫描版 PDF 逐页识别成纯文本。

    ## 流程

    1. PyMuPDF 打开，逐页 `get_pixmap(dpi=RENDER_DPI)` 渲染成 PNG 字节；
    2. 交给 RapidOCR 的 `__call__`（它接受 ndarray / 路径 / 字节）；
    3. 每页结果拼成一段，前面加 `[第 N 页]` 标记 —— **不是装饰**：
       分块是按字符偏移切的，没有页标记时用户拿到一段正文无法回溯是哪一页；
    4. 空页（< `MIN_PAGE_CHARS`）丢弃，记进 `pages_failed`。

    ## 为什么用 PyMuPDF 而不是 pdf2image

    `pdf2image` 要外部装 poppler（Windows 上是个 zip + PATH 配置），
    而 PyMuPDF 已经是项目依赖（`pymupdf>=1.24`），`get_pixmap` 一行搞定。

    ## 失败不中断

    单页渲染或识别抛异常时：记下页码、继续下一页。
    整篇失败（加密、文件损坏）才向上抛。
    """
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - 项目依赖里已有
        raise OcrUnavailable("缺少 PyMuPDF，无法渲染 PDF 页面") from exc

    engine = _load_engine()

    try:
        document = pymupdf.open(str(path))
    except Exception as exc:  # noqa: BLE001 - 损坏的 PDF 可能抛任意异常
        raise ValueError(f"PDF 无法打开：{exc}") from exc

    warnings: list[str] = [
        "OCR 只做纯文本提取，不做版面还原：双栏可能左右串行、表格会被读成逐行文字。",
    ]

    try:
        total = document.page_count
        limit = total if max_pages is None else min(total, max_pages)
        truncated = limit < total

        parts: list[str] = []
        failed: list[int] = []
        ok = 0

        for index in range(limit):
            page_no = index + 1  # 页码从 1 开始，见模块 docstring
            try:
                page = document.load_page(index)
                # alpha=False：去掉透明通道，OCR 引擎对 RGBA 支持不稳
                pixmap = page.get_pixmap(dpi=RENDER_DPI, alpha=False)
                image_bytes = pixmap.tobytes("png")

                raw, _elapsed = engine(image_bytes)
                text = _join_ocr_lines(raw)

                if len(text) < MIN_PAGE_CHARS:
                    # 空白页 / 整页插图：不算失败，但也不产正文
                    failed.append(page_no)
                    continue

                parts.append(f"[第 {page_no} 页]\n{text}")
                ok += 1
            except Exception as exc:  # noqa: BLE001 - 单页失败不影响整篇
                logger.warning("OCR 第 %s 页失败：%s", page_no, exc)
                failed.append(page_no)

        if truncated:
            # 文案用**实际生效的上限**而不是 `MAX_OCR_PAGES` 常量：
            # 调用方可以传更小的 `max_pages`（测试、或用户主动分批），
            # 写死常量会得到「上限 60 页，本次只识别了前 2 页」这种自相矛盾的提示。
            warnings.append(
                f"本次只识别了前 {limit} 页（单次上限 {limit} 页）；"
                f"剩余 {total - limit} 页未被索引，可分批处理。"
            )

        return OcrResult(
            text="\n\n".join(parts),
            pages_total=limit,
            pages_ok=ok,
            pages_failed=failed,
            truncated=truncated,
            remaining_pages=max(0, total - limit),
            warnings=warnings,
        )
    finally:
        document.close()


def _join_ocr_lines(raw) -> str:
    """把 RapidOCR 的原始返回拼成文本。

    ## 返回值形状（实测 rapidocr 1.3–1.4）

    ```
    result, elapsed = engine(image)
    # result: list[ [box, text, score], ... ]  或 None（什么都没识别到）
    # box:    [[x1,y1], [x2,y2], [x3,y3], [x4,y4]]  四点多边形
    ```

    ## 为什么要按 y 坐标分组

    引擎返回的顺序**不保证是阅读顺序**（同一行里左右两块可能颠倒、
    多栏情况下按检测框面积排）。同一行内按 x 排、行间按 y 排，
    比直接信任返回顺序更接近人读的顺序。

    容差 `line_tol = 10px`：同一行的框 y 值会因为字的上下伸展（如「g」的尾巴）
    差几个像素，严格相等的 y 分组会把一行拆成两行。
    """
    if not raw:
        return ""

    items: list[tuple[float, float, str]] = []
    for entry in raw:
        if not entry or len(entry) < 2:
            continue
        box, text = entry[0], entry[1]
        if not text or not isinstance(text, str):
            continue
        try:
            ys = [float(point[1]) for point in box]
            xs = [float(point[0]) for point in box]
            items.append((min(ys), min(xs), text.strip()))
        except (TypeError, ValueError, IndexError):
            # 框解析失败就当它是个没位置的片段，append 到末尾
            items.append((float("inf"), 0.0, str(text).strip()))

    if not items:
        return ""

    items.sort(key=lambda item: (item[0], item[1]))

    lines: list[str] = []
    current: list[str] = []
    current_y: float | None = None
    tolerance = 10.0

    for y, _x, text in items:
        if current_y is None or abs(y - current_y) <= tolerance:
            current.append(text)
            if current_y is None:
                current_y = y
        else:
            if current:
                lines.append("".join(current))
            current = [text]
            current_y = y

    if current:
        lines.append("".join(current))

    return "\n".join(line for line in lines if line.strip())
